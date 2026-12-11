import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { workItemLink } from "../../app/artifactLinks";
import { t } from "../../app/i18n";
import type { RunCtx } from "../../app/runCtx";
import { Icon, StatusBadge } from "../../app/ui";
import { pickFolder } from "../../service/tauriBridge";
import type { WorkItemSummary, WorkspaceSummary } from "../../types/service";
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
  const list = useCallback(() => service.listWorkItems({ limit }), [service, limit]);
  const { data: items, error } = useInboxQuery(list, 10_000, 0);
  const [text, setText] = useState("");
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState("");
  const request = useRef("");
  const mounted = useRef(false);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);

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

  return <section className="wi-page" aria-label={t("wi.items")}>
    <h2>{t("wi.items")}</h2>
    <form className="wi-capture" onSubmit={(e) => { e.preventDefault(); void capture(); }}>
      <label htmlFor="wi-idea">{t("wi.idea")}</label>
      <textarea id="wi-idea" rows={2} value={text} disabled={saving} placeholder={t("wi.idea-hint")}
        onChange={(e) => { setText(e.target.value); request.current = ""; }} />
      <button className="btn primary" disabled={saving || !text.trim()}><Icon name="plus" size={14} />{t("wi.capture")}</button>
    </form>
    {saveError && <p role="alert">{saveError}</p>}
    {error && <p role="alert">{error}</p>}
    {!items && !error && <p role="status">{t("settings.loading")}</p>}
    {items?.length === 0 && <p className="omni-empty">{t("wi.empty")}</p>}
    <ul className="wi-cards">
      {items?.map((item) => <li key={item.taskId}>
        <Link to={workItemLink(item.taskId)}>
          <div><strong>{item.goal || item.originalText}</strong>
            {item.repositoryRoot && <small>{item.repositoryRoot}</small>}
            {item.nextStep && <span>{t("wi.next")} · {item.nextStep}</span>}
          </div>
          <em>{t(!item.scopeRequested ? "wi.captured" : !item.verificationCommand ? "wi.await-scope" : item.adoptedVerificationRunId ? "wi.adopted" : "wi.confirmed")}</em>
          <Icon name="chevron-right" size={14} />
        </Link>
      </li>)}
    </ul>
    {items?.length === limit && <button className="ven-link" type="button" onClick={() => setLimit(limit + 100)}>{t("wi.more")}</button>}
  </section>;
}

function ScopeForm({ ctx, item, workspaces, busy, perform, close }: {
  ctx: RunCtx; item: WorkItemSummary; workspaces: WorkspaceSummary[]; busy: boolean; perform: Action; close: () => void;
}) {
  const [workspaceId, setWorkspaceId] = useState(item.workspaceId);
  const [picked, setPicked] = useState<WorkspaceSummary | null>(null);
  const [goal, setGoal] = useState(item.goal || item.originalText);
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
    if (await perform(() => ctx.service.confirmWorkItem({ taskId: item.taskId, workspaceId, goal, allowedPaths, verificationCommand: command }))) close();
  }}>
    <fieldset disabled={busy || picking} className="wi-fields"><legend>{t("wi.scope")}</legend>
      <label>{t("wi.goal")}<textarea rows={2} required value={goal} onChange={(e) => setGoal(e.target.value)} /></label>
      <label>{t("wi.repo")}<select required value={workspaceId} onChange={(e) => setWorkspaceId(e.target.value)}>
        <option value="">{t("wi.choose")}</option>
        {item.workspaceId && !options.some((w) => w.workspaceId === item.workspaceId) && <option value={item.workspaceId}>{item.repositoryRoot || item.workspaceId}</option>}
        {options.map((w) => <option key={w.workspaceId} value={w.workspaceId}>{w.displayName || w.path} · {w.path}</option>)}
      </select></label>
      {!item.repositoryRoot && <button className="ven-link" type="button" onClick={() => void chooseProject()}>{t("wi.browse")}</button>}
      {pickError && <p role="alert">{pickError}</p>}
      <label>{t("wi.paths")}<textarea required rows={2} placeholder={"src/parser.py\ntests/test_parser.py"} value={paths} onChange={(e) => setPaths(e.target.value)} /></label>
      <label>{t("wi.command")}<textarea required rows={2} spellCheck={false} value={command} onChange={(e) => setCommand(e.target.value)} /></label>
      <div className="wi-actions">
        <button className="btn primary" disabled={!workspaceId || !goal.trim() || !allowedPaths.length || !command.trim()}>{t("wi.confirm")}</button>
        <button className="ven-link" type="button" disabled={!goal.trim() || goal === item.goal} onClick={async () => {
          if (await perform(() => ctx.service.updateWorkItem({ taskId: item.taskId, goal, nextStep: item.nextStep }))) close();
        }}>{t("wi.save-goal")}</button>
        <button className="ven-link" type="button" onClick={close}>{t("wi.close")}</button>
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
      <button type="button" className="ven-link" disabled={busy} onClick={() => setDraft(item.nextStep)}>{t("wi.edit")}</button>
    </> : <form onSubmit={async (e) => {
      e.preventDefault();
      if (await perform(() => ctx.service.updateWorkItem({ taskId: item.taskId, goal: item.goal, nextStep: draft }))) setDraft(null);
    }}>
      <input id="wi-next" disabled={busy} value={draft} onChange={(e) => setDraft(e.target.value)} />
      <button className="ven-link" disabled={busy}>{t("wi.save")}</button>
      <button className="ven-link" type="button" disabled={busy} onClick={() => setDraft(null)}>{t("wi.close")}</button>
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
  const [editing, setEditing] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const busy = submitting || loadedRevision !== revision;
  const [actionError, setActionError] = useState("");
  const startRequest = useRef("");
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

  return <section className="wi-page" aria-label={t("wi.detail")}>
    <Link className="ven-link" to="/w/sun">‹ {t("wi.items")}</Link>
    {error && <p role="alert">{error}</p>}
    {actionError && <p role="alert">{actionError}</p>}
    {!item && !error && <p role="status">{t("settings.loading")}</p>}
    {item && data && <>
      <h2>{item.goal || t("wi.original")}</h2>
      <blockquote aria-label={t("wi.original")}>{item.originalText}</blockquote>
      <NextStep item={item} busy={busy} perform={perform} ctx={ctx} />
      {editing ? <ScopeForm ctx={ctx} item={item} workspaces={workspaces} busy={busy} perform={perform} close={() => setEditing(false)} /> : <>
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
          {item.verificationCommand && <button className="btn primary" type="button" disabled={busy} onClick={() => void perform(async () => {
            startRequest.current ||= crypto.randomUUID();
            const run = await service.startWorkItem({ taskId, requestId: startRequest.current });
            startRequest.current = "";
            if (mounted.current) navigate(workItemLink(taskId, run.runId), { replace: true });
          })}>{t(data.runs.length ? "wi.continue" : "wi.dispatch")}</button>}
        </div>
      </>}
      {item.baselineCommit && <div className="wi-version">
        <Icon name="layers" /><div><small>{t(adopted ? "wi.adopted-base" : "wi.initial-base")}</small>
        {adopted ? <Link to={workItemLink(taskId, adopted.runId)}><code>{adopted.candidateCommit}</code></Link>
          : <code>{item.baselineCommit}</code>}</div>
      </div>}
      <h3>{t("wi.attempts")} <small>{data.runs.length}</small></h3>
      {!data.runs.length && <p className="omni-empty">{t("wi.no-attempt")}</p>}
      <div className="wi-history">{data.runs.map((r) => <Link key={r.runId} to={workItemLink(taskId, r.runId)}
        aria-current={attempt?.runId === r.runId ? "true" : undefined}>
        <code>{r.runId}</code> <StatusBadge status={r.status} /> {adopted?.runId === r.runId && <span>{t("wi.adopted")}</span>}
      </Link>)}</div>
      {attempt && <section className="wi-attempt" aria-label={t("wi.result")}>
        {receipt && <><h4>{t(receipt.exitCode === 0 ? "wi.passed" : "wi.failed")}</h4>
          <dl className="wi-facts">
            <dt>{t("wi.base")}</dt><dd><code>{receipt.baseCommit}</code></dd>
            <dt>{t("wi.candidate")}</dt><dd><code>{receipt.candidateCommit}</code></dd>
            <dt>{t("wi.command")}</dt><dd><code>{receipt.command}</code></dd>
            <dt>{t("wi.exit-code")}</dt><dd>{receipt.exitCode}</dd>
          </dl>
          {receipt.exitCode === 0 && adopted?.runId !== receipt.runId && <button className="btn secondary" disabled={busy} type="button"
            onClick={() => void perform(() => service.adoptWorkItemVersion({ taskId, verificationRunId: receipt.runId }))}>{t("wi.adopt")}</button>}
        </>}
        <WorkItemResult key={attempt.runId} ctx={ctx} attempt={attempt} />
      </section>}
    </>}
  </section>;
}
