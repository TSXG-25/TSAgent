import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { workItemLink } from "../../app/artifactLinks";
import { t } from "../../app/i18n";
import type { RunCtx } from "../../app/runCtx";
import { Icon, StatusBadge } from "../../app/ui";
import { pickFolder } from "../../service/tauriBridge";
import type { DirectoryListing, WorkItemAttempt, WorkItemDetail, WorkItemScope, WorkItemSummary, WorkspaceSummary } from "../../types/service";
import WorkItemResult from "./WorkItemResult";
import { useInboxQuery } from "./useInboxQuery";

type Props = {
  ctx: RunCtx;
  onChange: () => void;
};
type Action = (operation: () => Promise<unknown>) => Promise<boolean>;
const message = (error: unknown) => error instanceof Error ? error.message : String(error);

export function WorkItemList({ ctx, onChange, workspaces }: Props & { workspaces: WorkspaceSummary[] }) {
  const { service } = ctx;
  const [limit, setLimit] = useState(100);
  const [listRev, setListRev] = useState(0);
  const list = useCallback(() => service.listWorkItems({ limit }), [service, limit]);
  const { data: items, error } = useInboxQuery(list, 10_000, listRev);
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
    <WorkBrief ctx={ctx} onChange={onChange} workspaces={workspaces} />
    <h3>{t("wi.recent")}</h3>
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
    {error && <p role="alert">{error}</p>}
    {!items && !error && <p role="status">{t("settings.loading")}</p>}
    {items?.length === 0 && <p className="omni-empty">{t("wi.empty")}</p>}
    {debouncedQuery && searchResults?.length === 0 && <p className="omni-empty">{t("wi.empty")}</p>}
    <ul className="wi-cards" data-merge={mergeMode || undefined}>
      {shown?.map((item) => <li key={item.taskId} data-merge-primary={mergePrimary === item.taskId || undefined}>
        <Link to={workItemLink(item.taskId)} onClick={(e) => {
          if (mergeMode) { e.preventDefault(); void pickMerge(item.taskId); }
        }}>
          <div><strong>{item.goal.split("\n")[0] || item.originalText}</strong>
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

const choices = ["deepseek-flash", "kimi-k3", "qwen3.8-max"].map(m => <option key={m}>{m}</option>);
const preparing = ["research", "skills", "examples"] as const;

function WorkBrief({ ctx, workspaces, detail, retry, onChange, close, improve }: Props & {
  workspaces: WorkspaceSummary[];
  detail?: WorkItemDetail;
  retry?: WorkItemAttempt;
  close?: () => void;
  improve?: WorkItemAttempt;
}) {
  const navigate = useNavigate();
  const { service } = ctx;
  const item = detail?.item;
  const input = useRef<HTMLTextAreaElement>(null);
  const location = useLocation();
  useEffect(() => {
    if (!item && location.search === "?new=work") input.current?.focus();
  }, [location.key]);
  const [text, setText] = useState(improve ? (improve.prompt || item!.originalText) + "\n" : retry?.prompt ?? (detail?.plan?.prompt || item?.goal || item?.originalText || ""));
  const [options, setOptions] = useState<Record<string,boolean>>(detail?.plan?.options ?? {});
  const [workspaceId, setWorkspaceId] = useState(item?.workspaceId || "");
  const [picked, setPicked] = useState<WorkspaceSummary>();
  const [directory, setDirectory] = useState<DirectoryListing>();
  const [initializeGit, setInitializeGit] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [topic, setTopic] = useState("");
  const [flash, setFlash] = useState(false);
  const [planner, setPlanner] = useState("deepseek-flash");
  const [coordinator, setCoordinator] = useState("deepseek-flash");
  const gateway = planner !== "deepseek-flash" || coordinator !== "deepseek-flash";
  const request = useRef("");
  const projects = workspaces.filter(w => w.path && !w.workspaceId.startsWith("ws-auto-"));
  if (picked && !projects.some(w => w.workspaceId === picked.workspaceId)) projects.push(picked);

  async function browse(path = "", select = false) {
    setBusy(true); setError("");
    try {
      // In Mini mode the repository is on the server. Local Finder paths refer to a different machine.
      if (!select && (import.meta.env.MODE === "mini" || service.mode === "mock")) {
        setDirectory(await service.listDirectory(path));
        return;
      }
      const folder = select ? path : (await pickFolder())?.path;
      if (!folder) return;
      const ws = await service.upsertWorkspace({
        sessionId: ctx.sessionId, workspaceId: folder, path: folder, displayName: folder.split("/").at(-1) || folder,
      });
      setDirectory(undefined);
      setPicked(ws); setWorkspaceId(ws.workspaceId); setInitializeGit(false); request.current = "";
    } catch (e) { setError(message(e)); }
    finally { setBusy(false); }
  }

  async function submit(plan: boolean) {
    setBusy(true); setError("");
    request.current ||= crypto.randomUUID();
    try {
      const work = item ? await service.reviseWorkItemGoal({
        taskId: item.taskId, newGoal: text, workspaceId, rewindRunId: retry?.runId, improveRunId: improve?.runId, revisionNote: item.nextStep,
      }) : await service.createWorkItem({ originalText: text, workspaceId, initializeGit, requestId: request.current });
      if (plan) {
        const run = await service.startRun({
          sessionId: work.sessionId, originPlanet: "sun", requestText: text.trim(),
          metadata: { project_plan: {
            task_id: work.taskId, research: !!options.research, skills: !!options.skills, examples: !!options.examples,
            ...(flash && { public_topic: topic.trim(), flash_design_review: true, planner, coordinator, allow_ogrouter: gateway }),
          } },
        });
        navigate(workItemLink(work.taskId) + "&planning=" + encodeURIComponent(run.runId));
      } else navigate(workItemLink(work.taskId));
      close?.(); onChange();
    } catch (e) { setError(message(e)); }
    finally { setBusy(false); }
  }

  const ready = !directory && !!workspaceId && !!text.trim() && (!flash || !!topic.trim());
  return <form className="wi-work-card" onSubmit={e => { e.preventDefault(); if (ready) void submit(true); }}>
    <fieldset disabled={busy}>
      {!item && <h2>{t("wi.assign")}</h2>}
      {item?.repositoryRoot ? <small className="wi-root"><Icon name="folder" />{item.repositoryRoot}</small> : <>
        <div className="wi-project-picker">
          <select required aria-label={t("wi.repo")} value={workspaceId}
            onChange={e => { setWorkspaceId(e.target.value); request.current = ""; setInitializeGit(false); }}>
            <option value="">{t("wi.choose")}</option>
            {projects.map(w => <option key={w.workspaceId} value={w.workspaceId}>{w.displayName} · {w.path}</option>)}
          </select>
          <button type="button" className="btn secondary" onClick={() => void browse()}><Icon name="folder" />{t("wi.browse")}</button>
        </div>
        {directory && <div className="wi-folders">
          <div className="wi-root"><button type="button" className="btn compact" disabled={directory.path === directory.parent}
            onClick={() => void browse(directory.parent)}>↑</button><code>{directory.path}</code></div>
          <div className="wi-folders-list">{directory.dirs.map(dir =>
            <button key={dir} type="button" className="btn compact" onClick={() => void browse(directory.path.replace(/\/$/, "") + "/" + dir)}>
              <Icon name="folder" />{dir}
            </button>)}</div>
          <div className="wi-actions">
            <button type="button" className="btn compact" onClick={() => setDirectory(undefined)}>{t("common.cancel")}</button>
            <button type="button" className="btn secondary" onClick={() => void browse(directory.path, true)}>{t("wi.useFolder")}</button>
          </div>
        </div>}
        <small>{t("wi.gitHelp")}</small>
        {!item && workspaceId && <label className="wi-option"><input type="checkbox" checked={initializeGit}
          onChange={e => { setInitializeGit(e.target.checked); request.current = ""; }} />{t("wi.initGit")}</label>}
      </>}
      {improve && item?.adoptedVerificationRunId !== improve.runId && <p className="wi-rewind">{t("wi.continueBase")}</p>}
      {retry && <p className="wi-rewind">{t("wi.retryPrompt", { commit: retry.baseCommit!.slice(0, 10) })}</p>}
      <textarea ref={input} className="wi-request" required aria-label={t(item ? "wi.goal" : "wi.idea")} rows={4}
        placeholder={t("wi.assign")} value={text} onChange={e => { setText(e.target.value); request.current = ""; }} />
      <div className="wi-options">
        {preparing.map(key => <label key={key} className="wi-option">
          <input type="checkbox" checked={!!options[key]} onChange={e => setOptions({ ...options, [key]: e.target.checked })} />
          {t(key === "research" ? "wi.researchOpt" : key === "skills" ? "wi.skillsOpt" : "wi.examplesOpt")}
        </label>)}
        <span className="wi-required">✓ {t("wi.needPlan")}</span>
      </div>
      {preparing.some(key => options[key]) && <small>{t("wi.publicHelp")}</small>}
      <details className="wi-cloud">
        <summary>{t("wi.planner")}</summary>
        <label className="wi-option"><input type="checkbox" checked={flash} onChange={e => setFlash(e.target.checked)} />{t("wi.planFlash")}</label>
        {flash && <>
          <input required maxLength={120} aria-label={t("wi.planTopic")} placeholder={t("wi.planTopic")} value={topic} onChange={e => setTopic(e.target.value)} />
          <label>{t("wi.planner")}<select value={planner} onChange={e => setPlanner(e.target.value)}>{choices}</select></label>
          <label>{t("wi.coordinator")}<select value={coordinator} onChange={e => setCoordinator(e.target.value)}>{choices}</select></label>
          {gateway && <small>{t("wi.gateway")}</small>}
        </>}
      </details>
      {error && <p role="alert">{error}</p>}
      <div className="wi-actions">
        {!item && <button type="button" className="btn compact" disabled={!!directory || !workspaceId || !text.trim()} onClick={() => void submit(false)}>{t("wi.keep")}</button>}
        {close && <button type="button" className="btn compact" onClick={close}>{t("wi.close")}</button>}
        <button type="submit" className="btn primary" disabled={!ready}>{t(retry ? "wi.rewindGo" : "wi.prepare")}</button>
      </div>
    </fieldset>
  </form>;
}

function codexLabel(model?: string, effort?: string) {
  return [model || t("wi.codex-default"), effort || t("settings.codex-auto")].join(" · ");
}

function CodexSelection({ ctx }: { ctx: RunCtx }) {
  const { service, sessionId } = ctx;
  const [label, setLabel] = useState("Codex");
  useEffect(() => {
    service.getSettings({ sessionId }).then(
      s => setLabel(codexLabel(s.codexModel, s.codexReasoningEffort)),
      e => setLabel(message(e)),
    );
  }, [service, sessionId]);
  return <strong>{label}</strong>;
}

function Confirmation({ ctx, detail, busy, submit, edit }: {
  ctx: RunCtx;
  detail: WorkItemDetail; busy: boolean; submit: (scope: WorkItemScope) => void; edit: () => void;
}) {
  const { item, plan } = detail;
  const [paths, setPaths] = useState((plan!.paths?.length ? plan!.paths : item.allowedPaths).join("\n"));
  const [command, setCommand] = useState(plan!.command || item.verificationCommand);
  const [managed, setManaged] = useState(true);
  const allowedPaths = paths.split("\n").map(s => s.trim()).filter(Boolean);
  return <form className="wi-work-card" onSubmit={e => {
    e.preventDefault();
    submit({ taskId: item.taskId, goal: plan!.text, workspaceId: item.workspaceId,
      allowedPaths, verificationCommand: command.trim(), aeliaManaged: managed, planRunId: plan!.runId });
  }}>
    <fieldset disabled={busy}>
      <h3>{t("wi.reviewPlan")}</h3>
      <pre className="wi-plan-body">{plan!.text}</pre>
      {item.workingCommit && <small>{t("wi.draftBase")} · <code>{item.workingCommit.slice(0, 10)}</code></small>}
      <small className="wi-root"><Icon name="folder" />{item.repositoryRoot}</small>
      <label>{t("wi.paths")}<textarea rows={2} required value={paths} onChange={e => setPaths(e.target.value)} /></label>
      <label>{t("wi.command")}<textarea rows={2} required value={command} spellCheck={false} onChange={e => setCommand(e.target.value)} /></label>
      <CodexSelection ctx={ctx} />
      <small>{t("wi.confirmHelp")}</small>
      <label className="wi-option"><input type="checkbox" checked={managed} onChange={e => setManaged(e.target.checked)} />{t("wi.manage")}</label>
      <div className="wi-actions">
        <button type="button" className="btn secondary" onClick={edit}>{t("wi.editPlan")}</button>
        <button className="btn primary" disabled={!allowedPaths.length || !command.trim()}>{t("wi.confirmWork")}</button>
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

export function WorkItemPage({ ctx, taskId, linkedRun, workspaces, onChange }: Props & {
  taskId: string; linkedRun: string | null; workspaces: WorkspaceSummary[];
}) {
  const { service } = ctx;
  const navigate = useNavigate();
  const read = useCallback(() => service.getWorkItem({ taskId }), [service, taskId]);
  const [revision, setRevision] = useState(0);
  const { data, error, loadedRevision } = useInboxQuery(read, 3000, revision);
  const [searchParams] = useSearchParams();
  const pendingPlan = searchParams.get("planning");
  const [draft, setDraft] = useState<{ retry?: WorkItemAttempt; improve?: WorkItemAttempt }>();
  const [endedPlan, setEndedPlan] = useState("");
  const [vision, setVision] = useState("");
  const plan = data?.plan;
  const [submitting, setSubmitting] = useState(false);
  const busy = submitting || loadedRevision !== revision;
  const [actionError, setActionError] = useState("");
  const [dispatchFailed, setDispatchFailed] = useState(false);
  const [dispatch, setDispatch] = useState<{ requestId: string; feedbackRunId?: string; resumeRunId?: string } | null>(null);
  const mounted = useRef(false);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);

  function refresh() { setRevision(i => i + 1); onChange(); }
  async function perform(operation: () => Promise<unknown>) {
    setSubmitting(true); setActionError("");
    try {
      await operation();
      return true;
    } catch (e) {
      setActionError(message(e));
      return false;
    } finally {
      if (mounted.current) { setSubmitting(false); refresh(); }
    }
  }

  function followLatest() {
    setDispatch(null);
    setDispatchFailed(false);
    navigate(workItemLink(taskId), { replace: true });
  }

  async function confirm(scope: WorkItemScope) {
    await perform(async () => {
      await service.confirmWorkItem(scope);
      setDispatchFailed(true);
      await service.startWorkItem({ taskId, requestId: crypto.randomUUID(),
        approvedModel: scope.aeliaManaged ? "aelia" : "codex" });
      followLatest();
    });
  }

  const adopted = data?.verifications.find(v => v.runId === data.item.adoptedVerificationRunId);
  const attempt = linkedRun ? data?.runs.find(r => r.runId === linkedRun) : data?.runs[0];
  const receipt = attempt && data?.verifications.find(v => v.runId === attempt.runId);
  const item = data?.item;
  const progress = attempt?.progress;
  const trial = attempt && data?.runs.find(r => r.progress?.trial === attempt.runId);
  const recovered = attempt && data?.runs.find(r => r.progress?.parent === attempt.runId);
  const active = data?.runs.find(r => ["active", "pending", "cancelling", "blocked"].includes(r.status));
  const planning = plan && ["active", "pending", "cancelling", "blocked"].includes(plan.status);
  const awaitingPlan = !!pendingPlan && !plan && endedPlan !== pendingPlan;
  const isRunning = !!(active || planning || awaitingPlan);
  const planned = plan?.status === "completed" && !!plan.text && item?.repositoryRoot;
  const showReview = planned && !item?.verificationCommand && !draft;
  const showBrief = !isRunning && (draft || (!showReview && !item?.verificationCommand));
  const showAttempt = attempt && !draft && !showReview && !planning && !awaitingPlan;
  const showResult = showAttempt && (linkedRun || item?.verificationCommand);
  const retryable = attempt?.baseCommit && attempt.prompt && !isRunning;
  function launch(feedbackRunId?: string, resumeRunId?: string, trialRunId?: string) {
    const request = { requestId: crypto.randomUUID(), feedbackRunId, resumeRunId, trialRunId,
      ...(trialRunId && vision && { visionModel: vision }) };
    if (!item?.aeliaManaged && !trialRunId && !(resumeRunId && (progress?.stage === "candidate" || progress?.trial))) return setDispatch(request);
    void perform(async () => {
      await service.startWorkItem({ taskId, ...request, approvedModel: item?.aeliaManaged ? "aelia" : "codex" });
      followLatest();
    });
  }

  const planRunId = plan?.runId ?? pendingPlan;
  return <section className="wi-page" aria-label={t("wi.detail")}>
    <Link className="btn compact" to="/w/sun">‹ {t("wi.items")}</Link>
    {error && <p role="alert">{error}</p>}
    {actionError && <p role="alert">{actionError}</p>}
    {!item && !error && <p role="status">{t("settings.loading")}</p>}
    {item && data && <>
      {!showReview && !showBrief && <header className="wi-minimal-head">
        <h2>{(plan?.prompt || item.goal || item.originalText).split("\n")[0]}</h2>
        {item.repositoryRoot && <small className="wi-root"><Icon name="folder" />{item.repositoryRoot}</small>}
      </header>}
      {isRunning && <div className="wi-running-wave" role="status" aria-live="polite">
        <span className="wi-running-dot" aria-hidden="true" />
        <span>{active?.status === "cancelling" || plan?.status === "cancelling" ? t("wi.pausing")
          : active ? t(active.progress?.stage === "candidate" ? "wi.verifyNow" : "wi.implementing") : t("wi.planningNow")}</span>
        <button className="btn compact" type="button" disabled={busy || active?.status === "cancelling" || plan?.status === "cancelling"}
          onClick={() => void perform(() => active ? service.stopWorkItem({ taskId }) : service.cancelRun({
            sessionId: plan?.sessionId || item.sessionId, runId: planRunId!, requestedBy: service.identity.userId,
          }))}>{t("wi.pause")}</button>
      </div>}
      {planRunId && !draft && (planning || awaitingPlan || plan?.status !== "completed") &&
        <WorkItemResult key={planRunId} ctx={ctx} onEnd={setEndedPlan} attempt={{ runId: planRunId, sessionId: plan?.sessionId || item.sessionId,
          status: plan?.status || "pending", updatedAt: item.updatedAt }} />}
      {showBrief && <>
        {plan && !draft && plan.status !== "completed" && <p role="status">{t(plan.status === "cancelled" ? "wi.paused" : "wi.planProblem")}</p>}
        <WorkBrief key={draft?.retry?.runId ?? plan?.runId ?? taskId} detail={data} workspaces={workspaces} ctx={ctx}
          retry={draft?.retry} improve={draft?.improve} onChange={refresh} close={draft ? () => setDraft(undefined) : undefined} />
      </>}
      {showReview && <Confirmation ctx={ctx} key={plan!.runId} detail={data} busy={busy} submit={confirm} edit={() => setDraft({})} />}
      {item.verificationCommand && !draft && !isRunning && !dispatch && <div className="wi-actions">
        {retryable && <button type="button" className="btn secondary" disabled={busy} onClick={() => setDraft({ retry: attempt })}>{t("wi.redo")}</button>}
        {!retryable && <button type="button" className="btn secondary" disabled={busy} onClick={() => setDraft({})}>{t("wi.editPlan")}</button>}
        {(!attempt || dispatchFailed) && <button type="button" className="btn primary" disabled={busy} onClick={() => launch()}>{t(item.aeliaManaged ? "wi.delegate" : "wi.dispatch")}</button>}
      </div>}
      {showResult && attempt && <section className="wi-attempt" aria-label={t("wi.result")}>
        {attempt.prompt && <blockquote>{attempt.prompt}</blockquote>}
        {attempt.status === "cancelled" && <p role="status">{t("wi.paused")}</p>}
        {active && active.runId !== attempt.runId && <Link to={workItemLink(taskId)}>{t("wi.working")}</Link>}
        {progress && <>
          {progress.detail && <p>{progress.detail}</p>}
          {progress.error === "CODEX_QUOTA" && <p>{t("wi.retryAt")} {progress.retryAt || "—"}</p>}
          {recovered ? <Link to={workItemLink(taskId, recovered.runId)}>{t("wi.resumed")}</Link> :
            (!receipt || progress.error === "WORK_ITEM_VERIFICATION_FAILED") && !dispatch && item.verificationCommand &&
            ["failed","cancelled","timed_out"].includes(attempt.status) &&
            ["draft","interrupted","planned","candidate","trial","trial_paused"].includes(progress.stage) &&
            <button type="button" className="btn primary" disabled={busy || isRunning} onClick={() => launch(undefined, attempt.runId)}>
              {t(progress.trial ? "wi.trialContinue" : progress.stage === "candidate" ? "wi.recheck" : "wi.recover")}
            </button>}
        </>}
        {receipt && <><h4>{t(receipt.exitCode === 0 ? "wi.passed" : "wi.failed")}</h4>
          {receipt.exitCode !== 0 && progress?.canRework && !dispatch && !!item.verificationCommand &&
            <button className="btn secondary" disabled={busy || isRunning} type="button" onClick={() => launch(receipt.runId)}>{t("wi.rework")}</button>}
          {receipt.exitCode === 0 && <div className="wi-actions">
            {adopted?.runId !== receipt.runId && <button className="btn primary" disabled={busy || isRunning} type="button"
              onClick={() => void perform(() => service.adoptWorkItemVersion({ taskId, verificationRunId: receipt.runId }))}>{t("wi.adopt")}</button>}
            <button className="btn secondary" type="button" disabled={busy || isRunning} onClick={() => setDraft({ improve: attempt })}>{t("wi.improve")}</button>
          </div>}
        </>}
        <WorkItemResult key={attempt.runId} ctx={ctx} attempt={attempt} />
      </section>}
      {dispatch && item.verificationCommand && <section className="wi-version">
        <div><CodexSelection ctx={ctx} /><p>{t("wi.quota")}</p>
          {dispatch.feedbackRunId && <p>{t("wi.rework")} · {dispatch.feedbackRunId}</p>}
          <button className="btn secondary" type="button" disabled={busy} onClick={() => setDispatch(null)}>{t("common.cancel")}</button>
          <button className="btn primary" type="button" disabled={busy} onClick={() => void perform(async () => {
            await service.startWorkItem({ taskId, ...dispatch, approvedModel: "codex" });
            followLatest();
          })}>{t("wi.authorize")}</button>
        </div>
      </section>}
      <details className="wi-advanced-fold" open={!!linkedRun || undefined}>
        <summary>{t("wi.projectInfo")}</summary>
        <div className="wi-advanced-inner">
          <blockquote aria-label={t("wi.original")}>{item.originalText}</blockquote>
          <NextStep item={item} busy={busy} perform={perform} ctx={ctx} />
          {plan && <button type="button" className="btn compact" onClick={() => ctx.openRun(plan.runId, plan.sessionId)}>{t("wi.planRun")}</button>}
          {data.delivery && <button type="button" className="btn compact"
            onClick={() => ctx.openRun(data.delivery!.runId, data.delivery!.sessionId)}>{t("wi.deliveryReport")}</button>}
          {item.baselineCommit && <div className="wi-version">
            <Icon name="layers" /><div>
            {item.workingCommit && <p>{t("wi.draftBase")} · <code>{item.workingCommit}</code></p>}
            <small>{t(adopted ? "wi.adopted-base" : "wi.initial-base")}</small>
            {adopted ? <Link to={workItemLink(taskId, adopted.runId)}><code>{adopted.candidateCommit}</code></Link>
              : <code>{item.baselineCommit}</code>}</div>
          </div>}
          {data.runs.length > 0 && <>
            <h3>{t("wi.attempts")} <small>{data.runs.length}</small></h3>
            <div className="wi-history">{data.runs.map((r) => <Link key={r.runId} to={workItemLink(taskId, r.runId)}
              aria-current={attempt?.runId === r.runId ? "true" : undefined}>
              <code>{r.prompt?.slice(0,60) || r.runId}</code> <StatusBadge status={r.status} /> {adopted?.runId === r.runId && <span>{t("wi.adopted")}</span>}
            </Link>)}</div>
          </>}
          {progress && <div className="wi-next">
            <strong>{t("wi.checkpoint")} · {progress.stage} · {codexLabel(progress.model, progress.effort)} × {progress.calls}</strong>
            {progress.parent && <Link to={workItemLink(taskId, progress.parent)}>{t("wi.from")} {progress.parent}</Link>}
            {progress.plan && <details><summary>{t("wi.plan")}</summary><pre>{progress.plan}</pre></details>}
            {progress.commit && <code>{progress.commit}</code>}
            {progress.files.length > 0 && <pre>{progress.files.join("\n")}</pre>}
            {progress.report && <details><summary>{t("wi.trialReport")}</summary><pre>{progress.report}</pre></details>}
          </div>}
          {receipt && <dl className="wi-facts">
            <dt>{t("wi.base")}</dt><dd><code>{receipt.baseCommit}</code></dd>
            <dt>{t("wi.candidate")}</dt><dd><code>{receipt.candidateCommit}</code></dd>
            <dt>{t("wi.command")}</dt><dd><code>{receipt.command}</code></dd>
            <dt>{t("wi.exit-code")}</dt><dd>{receipt.exitCode}</dd>
          </dl>}
            {receipt?.exitCode === 0 && attempt && item.allowedPaths.includes("index.html") && (trial ?
              <Link to={workItemLink(taskId, trial.runId)}>{t("wi.trialReport")}</Link> :
              <><label>{t("wi.mentor")}<select disabled={busy || isRunning} value={vision} onChange={e => setVision(e.target.value)}>
                <option value="">{t("wi.localOnly")}</option>{choices}
              </select></label>
              {vision && <small>{t("wi.shareWindow")} {vision !== "deepseek-flash" && t("wi.gateway")}</small>}
              <button type="button" className="btn secondary" disabled={busy || isRunning}
                onClick={() => launch(undefined, undefined, attempt.runId)}>{t(item.aeliaManaged ? "wi.managedTrial" : "wi.trial")}</button></>)}
        </div>
      </details>
    </>}
  </section>;
}
