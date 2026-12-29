import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { clearDraftIfUnchanged, draftKey, useDraft } from "../../app/draftStore";
import { workItemLink } from "../../app/artifactLinks";
import { t } from "../../app/i18n";
import type { RunCtx } from "../../app/runCtx";
import { Icon, MarkdownText, ShortPath, StatusBadge } from "../../app/ui";
import { pickFolder } from "../../service/tauriBridge";
import type { DirectoryListing, SettingsSummary, WorkItemAttempt, WorkItemDetail, WorkItemDispatch, WorkItemScope, WorkItemSummary, WorkspaceSummary } from "../../types/service";
import WorkItemResult, { mini, WorkLocation } from "./WorkItemResult";
import { useInboxQuery } from "./useInboxQuery";

type Props = {
  ctx: RunCtx;
  onChange: () => void;
};
type Action = (operation: () => Promise<unknown>) => Promise<boolean>;
const message = (error: unknown) => error instanceof Error ? error.message : String(error);

export function WorkItemList({ ctx, onChange, selected, running, revision }: Props & { selected: string | null; running: boolean; revision: number }) {
  const { service } = ctx;
  const [limit, setLimit] = useState(100);
  const [expanded, setExpanded] = useState(false);
  const list = useCallback(() => service.listWorkItems({ limit }), [service, limit]);
  const { data: items, error } = useInboxQuery(list, 10_000, revision);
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
  const { data: searchResults } = useInboxQuery(search, 30_000, revision);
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
      if (mounted.current) { setMergeMode(false); setMergePrimary(null); onChange(); }
    } catch (e) {
      setMergeError(message(e));
    } finally { setMerging(false); }
  }

  const briefActive = brief && (brief.summary || brief.pendingDecisions.length > 0 || brief.notifications.length > 0);

  return <aside className="omni-rail chat-rail wi-rail" aria-label={t("wi.items")}>
    <button type="button" className="session-disclosure" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
      {t("wi.items")} <Icon name="chevron-down" size={15} />
    </button>
    <div className="omni-rail-top">
      <Link className="btn chat-new" to="/w/sun?new=work" onClick={() => setExpanded(false)}>＋ {t("wi.newWork")}</Link>
      <div className="wi-list-tools">
        <input type="search" aria-label={t("wi.search")} placeholder={t("wi.search")} value={query}
          onChange={(e) => setQuery(e.target.value)} />
        <button type="button" className="btn compact" aria-pressed={mergeMode} onClick={() => {
          setMergeMode((v) => !v); setMergePrimary(null); setMergeError("");
        }}>{t("wi.merge")}</button>
      </div>
    </div>
    <div className="omni-sess-scroll">
      {briefActive && <details className="wi-brief">
        <summary>{t("wi.brief")} · {t("wi.brief-counts", {
          done: brief.completedCount, pending: brief.pendingDecisions.length, failed: brief.failedCount,
        })}</summary>
        {brief.summary && <div className="wi-brief-summary"><MarkdownText text={brief.summary} /></div>}
        {brief.notifications.length > 0 && <ul>
          {brief.notifications.map((note, i) => <li key={i}>
            <Link to={workItemLink(note.taskId)}>{note.title || note.taskId}</Link>
            {note.detail && <small> · {note.detail}</small>}
          </li>)}
        </ul>}
      </details>}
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
          <Link aria-current={selected === item.taskId ? "page" : undefined} to={workItemLink(item.taskId)} onClick={(e) => {
            if (mergeMode) { e.preventDefault(); void pickMerge(item.taskId); } else setExpanded(false);
          }}>
            <div><strong>{item.goal.split("\n")[0] || item.originalText}</strong>
              {item.repositoryRoot && <small><ShortPath path={item.repositoryRoot} /></small>}
            </div>
            <em>{t((selected === item.taskId ? running : ctx.runs.some(r => r.sessionId === item.sessionId && ["active", "pending", "cancelling", "blocked"].includes(r.status)))
              ? "wi.running" : !item.scopeRequested ? "wi.captured" : !item.verificationCommand ? "wi.await-scope"
              : item.adoptedVerificationRunId ? "wi.adopted" : "wi.ready")}</em>
          </Link>
        </li>)}
      </ul>
      {!debouncedQuery && items?.length === limit && <button className="btn compact" type="button" onClick={() => setLimit(limit + 100)}>{t("wi.more")}</button>}
    </div>
  </aside>;
}

const choices = ["deepseek-flash", "kimi-k3", "qwen3.8-max"].map(m => <option key={m}>{m}</option>);
const preparing = ["research", "skills", "examples"] as const;

async function startPlan(service: RunCtx["service"], work: WorkItemSummary, requestText: string, options: Record<string, unknown>) {
  const run = await service.startRun({
    sessionId: work.sessionId, originPlanet: "sun", requestText,
    metadata: { project_plan: { task_id: work.taskId, ...options } },
  });
  return workItemLink(work.taskId) + "&planning=" + encodeURIComponent(run.runId);
}

export function WorkBrief({ ctx, workspaces, detail, retry, onChange, close, improve }: Props & {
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
  const [folderName, setFolderName] = useState("");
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

  async function browse(path = "", select = false, create = false) {
    setBusy(true); setError("");
    try {
      // In Mini mode the repository is on the server. Local Finder paths refer to a different machine.
      if (!select && (mini || service.mode === "mock")) {
        setDirectory(await service.listDirectory(path));
        return;
      }
      const folder = create ? (await service.createDirectory(path, folderName.trim())).path : select ? path : (await pickFolder())?.path;
      if (!folder) return;
      const ws = await service.upsertWorkspace({
        sessionId: ctx.sessionId, workspaceId: folder, path: folder, displayName: folder.split("/").at(-1) || folder,
      });
      setDirectory(undefined);
      setPicked(ws); setWorkspaceId(ws.workspaceId); setInitializeGit(create); setFolderName(""); request.current = "";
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
        navigate(await startPlan(service, work, text.trim(), {
          research: !!options.research, skills: !!options.skills, examples: !!options.examples,
          ...(flash && { public_topic: topic.trim(), flash_design_review: true, planner, coordinator, allow_ogrouter: gateway }),
        }));
      } else navigate(workItemLink(work.taskId));
      close?.(); onChange();
    } catch (e) { setError(message(e)); }
    finally { setBusy(false); }
  }

  const ready = !directory && !!workspaceId && !!text.trim() && (!flash || !!topic.trim());
  return <form className="wi-work-card" onSubmit={e => { e.preventDefault(); if (ready) void submit(true); }}>
    <fieldset disabled={busy}>
      {!item && <h2>{t("wi.assign")}</h2>}
      {item?.repositoryRoot ? <WorkLocation path={item.repositoryRoot} /> : <>
        <div className="wi-project-picker">
          <select required aria-label={t("wi.repo")} value={workspaceId}
            onChange={e => { setWorkspaceId(e.target.value); request.current = ""; setInitializeGit(false); }}>
            <option value="">{t("wi.choose")}</option>
            {projects.map(w => <option key={w.workspaceId} value={w.workspaceId} title={w.path}>{w.displayName}</option>)}
          </select>
          <button type="button" className="btn secondary" onClick={() => void browse()}><Icon name="folder" />{t("wi.browse")}</button>
        </div>
        {directory && <div className="wi-folders">
          <div className="wi-root"><button type="button" className="btn compact" disabled={directory.path === directory.parent}
            onClick={() => void browse(directory.parent)}>↑</button><ShortPath path={directory.path} /></div>
          {!directory.dirs.length && ["Projects", "Documents", "Desktop", "Downloads"].includes(directory.path.split("/").at(-1)!) &&
            <small>{t("wi.parentHint")}</small>}
          <div className="wi-project-picker">
            <input aria-label={t("wi.folderName")} placeholder={t("wi.folderName")} value={folderName} onChange={e => setFolderName(e.target.value)} />
            <button type="button" className="btn compact" disabled={!folderName.trim()} onClick={() => void browse(directory.path, true, true)}>
              ＋ {t("wi.createFolder")}
            </button>
          </div>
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
  const [settings, setSettings] = useState<SettingsSummary | string>("Codex");
  useEffect(() => {
    service.getSettings({ sessionId }).then(setSettings, e => setSettings(message(e)));
    const update = (event: Event) => setSettings((event as CustomEvent<SettingsSummary>).detail);
    window.addEventListener("codex-settings-saved", update);
    return () => window.removeEventListener("codex-settings-saved", update);
  }, [service, sessionId]);
  if (typeof settings === "string") return <strong>{settings}</strong>;
  return <><strong>{codexLabel(settings.codexModel, settings.codexReasoningEffort)}</strong>{" "}
    <span className="wi-machine">{t(settings.codexExternalAccess ? "wi.external" : "wi.offline")}</span></>;
}

function Confirmation({ ctx, detail, busy, submit, edit, research }: {
  ctx: RunCtx;
  detail: WorkItemDetail; busy: boolean; submit: (scope: WorkItemScope) => void; edit: () => void;
  research: (newGoal: string) => void;
}) {
  const { item, plan } = detail;
  const [paths, setPaths] = useState(plan!.paths?.join("\n") || ".");
  const [command, setCommand] = useState(plan!.command || item.verificationCommand);
  const [managed, setManaged] = useState(true);
  const questions = plan!.questions ?? [];
  const allowedPaths = paths.split("\n").map(s => s.trim()).filter(Boolean);
  function collectAnswers(element: HTMLFormElement) {
    const form = new FormData(element);
    const answers = questions.map((q, i) => {
      const note = String(form.get("note-" + i)).trim();
      const choice = form.get("choice-" + i);
      return "- " + q.question + " " + choice + (note ? " — " + note : "");
    });
    const extra = String(form.get("direction")).trim();
    if (extra) answers.push("- " + t("wi.extra") + " — " + extra);
    return answers.join("\n");
  }
  return <form className="wi-work-card" onSubmit={e => {
    e.preventDefault();
    submit({ taskId: item.taskId, goal: plan!.text, workspaceId: item.workspaceId, clarifications: collectAnswers(e.currentTarget),
      allowedPaths, verificationCommand: command.trim(), aeliaManaged: managed, planRunId: plan!.runId });
  }} onKeyDown={e => {
    if (e.target instanceof HTMLInputElement && e.target.type === "text" &&
        e.key === "Enter" && !e.nativeEvent.isComposing && e.keyCode !== 229) e.preventDefault();
  }}>
    <fieldset disabled={busy}>
      <h3>{t("wi.reviewPlan")}</h3>
      <div className="wi-plan-body"><MarkdownText text={plan!.text} /></div>
      {item.workingCommit && <small>{t("wi.draftBase")} · <code>{item.workingCommit.slice(0, 10)}</code></small>}
      <WorkLocation path={item.repositoryRoot} />
      {questions.length > 0 && <section className="wi-questions">
        <h4>{t("wi.questions")}</h4>
        {questions.map((q, i) => <fieldset key={i}>
          <legend>{i + 1}. {q.question}</legend>
          <div className="wi-options">
            {q.options.map(option => <label key={option} className="wi-option">
              <input type="radio" name={"choice-" + i} value={option} defaultChecked={option === q.default} />
              {option}{option === q.default && <small>{t("wi.recommend")}</small>}
            </label>)}
          </div>
          <input name={"note-" + i} placeholder={t("wi.answerNote")} aria-label={q.question + " " + t("wi.answerNote")} />
        </fieldset>)}
      </section>}
      <input className="wi-direction" name="direction" placeholder={t("wi.direction")} aria-label={t("wi.direction")} />
      <div><CodexSelection ctx={ctx} /></div>
      <details className="wi-scope" open={!allowedPaths.length || !command.trim() || undefined}>
        <summary>{t("wi.scopeSettings")}</summary>
        <label>{t("wi.paths")}<textarea rows={2} required value={paths} onChange={e => setPaths(e.target.value)} /></label>
        <label>{t("wi.command")}<textarea rows={2} required value={command} spellCheck={false} onChange={e => setCommand(e.target.value)} /></label>
        <small>{t("wi.confirmHelp")}</small>
        <label className="wi-option"><input type="checkbox" checked={managed} onChange={e => setManaged(e.target.checked)} />{t("wi.manage")}</label>
      </details>
      <div className="wi-actions">
        <button type="button" className="btn secondary" onClick={edit}>{t("wi.editPlan")}</button>
        <button type="button" className="btn secondary" onClick={e => {
          const base = plan!.prompt || item.goal || item.originalText;
          const answers = collectAnswers(e.currentTarget.form!);
          research(answers ? base + "\n\n### " + t("wi.confirmedAnswers") + "\n" + answers : base);
        }}>{t("wi.researchAgain")}</button>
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

function Elapsed({ ctx, runId, sessionId }: { ctx: RunCtx; runId: string; sessionId: string }) {
  const [start, setStart] = useState(Date.now);
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    void ctx.service.getRun({ runId, sessionId }).then(run => {
      const created = Date.parse(run.createdAt);
      if (Number.isFinite(created)) setStart(created);
    }, ctx.reportError);
    return () => clearInterval(timer);
  }, [ctx.service, runId, sessionId]);
  const seconds = Math.max(0, Math.floor((now - start) / 1000));
  return <time aria-live="off">{[Math.floor(seconds / 60), seconds % 60].map(n => String(n).padStart(2, "0")).join(":")}</time>;
}

function RoundPrompt({ text }: { text: string }) {
  const ref = useRef<HTMLQuoteElement>(null);
  const [long, setLong] = useState(false);
  const [expanded, setExpanded] = useState(false);
  useEffect(() => {
    const el = ref.current!;
    if (!expanded) setLong(el.scrollHeight > el.clientHeight || text.split("\n").length > 3);
  }, [text, expanded]);
  return <>
    <blockquote ref={ref} className={expanded ? "" : "wi-clamp"}>{text}</blockquote>
    {long && <button type="button" aria-expanded={expanded} className="btn compact"
      onClick={() => setExpanded(!expanded)}>{t(expanded ? "wi.deliveryCollapse" : "wi.fullPrompt")}</button>}
  </>;
}

function EarlierRound({ ctx, attempt, detail }: { ctx: RunCtx; attempt: WorkItemAttempt; detail: WorkItemDetail }) {
  const [open, setOpen] = useState(false);
  const receipt = detail.verifications.find(v => v.runId === attempt.runId);
  return <details className="wi-round" onToggle={e => setOpen(e.currentTarget.open)}>
    <summary>
      <span>{attempt.prompt || attempt.runId}</span>
      <StatusBadge status={attempt.status} />
      {receipt?.exitCode === 0 && <small>✓ {t(detail.item.adoptedVerificationRunId === attempt.runId ? "wi.adopted" : "wi.passed")}</small>}
    </summary>
    {open && <>
      <Link to={workItemLink(detail.item.taskId, attempt.runId)}>{t("wi.deliveryDetail")}</Link>
      <WorkItemResult ctx={ctx} attempt={attempt} exitCode={receipt?.exitCode} root={detail.item.repositoryRoot} />
    </>}
  </details>;
}

function EditVerification({ command, busy, submit }: {
  command: string; busy: boolean; submit: (command: string) => void;
}) {
  const [text, setText] = useState(command);
  return <details className="wi-scope">
    <summary>{t("wi.editCheck")}</summary>
    <label>{t("wi.command")}<textarea rows={2} spellCheck={false} value={text} disabled={busy}
      onChange={e => setText(e.target.value)} /></label>
    <button type="button" className="btn primary" disabled={busy || !text.trim()}
      onClick={() => submit(text.trim())}>{t("wi.recheck")}</button>
  </details>;
}

function ContinueWork({ ctx, data, busy, running, perform, followLatest }: {
  ctx: RunCtx; data: WorkItemDetail; busy: boolean; running: boolean; perform: Action; followLatest: () => void;
}) {
  const { item, verifications, runs } = data;
  const key = draftKey(ctx.service.identity.tenantId, item.sessionId, "work-continue");
  const [draft, setDraft] = useDraft(key);
  const passed = verifications.find(v => v.exitCode === 0);
  const base = passed?.candidateCommit || runs[0]?.progress?.commit || verifications[0]?.candidateCommit;
  const instruction = draft.text.trim();
  async function send() {
    if (!instruction || busy || running) return;
    await perform(async () => {
      await ctx.service.continueWorkItem({ taskId: item.taskId, requestId: crypto.randomUUID(), instruction,
        approvedModel: item.aeliaManaged ? "aelia" : "codex" });
      clearDraftIfUnchanged(key, draft);
      followLatest();
    });
  }
  return <form className="chat-compose wi-compose" onSubmit={e => { e.preventDefault(); void send(); }}>
    <small>{passed ? t("wi.latestPass", { commit: base!.slice(0, 8) }) : base ? t("wi.lastDraft") : t("wi.initialBase")}
      {" · "}{t("wi.reuseScope")} · <CodexSelection ctx={ctx} /></small>
    <textarea aria-label={t("wi.followUp")} placeholder={t("wi.followUp")} rows={2} value={draft.text}
      onChange={e => setDraft({ ...draft, text: e.target.value })}
      onKeyDown={e => {
        if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing && e.keyCode !== 229) {
          e.preventDefault(); void send();
        }
      }} />
    {running ? <button type="button" className="btn secondary" disabled={busy || runs.some(r => r.status === "cancelling")}
      onClick={() => void perform(() => ctx.service.stopWorkItem({ taskId: item.taskId }))}>{t("wi.pause")}</button>
      : <button className="btn primary" type="submit" disabled={busy || !instruction}>{t("wi.send")}</button>}
  </form>;
}

function VersionActions({ ctx, item, runId, disabled, perform }: {
  ctx: RunCtx; item: WorkItemSummary; runId: string; disabled: boolean; perform: Action;
}) {
  const [preview, setPreview] = useState("");
  const [copied, setCopied] = useState("");
  const adopted = item.adoptedVerificationRunId === runId;
  const source = "aelia-mini:" + item.repositoryRoot;
  const clone = "git clone '" + source.replace(/'/g, "'\\''") + "'";
  const copy = (text: string) => void perform(async () => {
    await navigator.clipboard.writeText(text);
    setCopied(text);
  });
  async function reveal(path: string) {
    if (!(await ctx.service.revealPath(path)).revealed) throw new Error(t("wi.openFailed"));
  }
  return <>
    {!adopted ? <button type="button" className="btn primary" disabled={disabled}
      onClick={() => void perform(() => ctx.service.adoptWorkItemVersion({ taskId: item.taskId,
        verificationRunId: runId, applyToWorkspace: true }))}>{t("wi.adopt")}</button>
      : mini ? <button type="button" title={clone} className="btn secondary" onClick={() => copy(clone)}>
        {t(copied === clone ? "wi.copied" : "wi.clone")}</button>
      : <button type="button" className="btn secondary" onClick={() => void perform(() => reveal(item.repositoryRoot))}>{t("wi.finder")}</button>}
    <button type="button" className="btn secondary" disabled={disabled} onClick={() => void perform(async () => {
      const { path } = await ctx.service.previewWorkItemVersion({ taskId: item.taskId, runId });
      setPreview(path);
      if (!mini) await reveal(path);
    })}>{t("wi.preview")}</button>
    {mini && preview && <button type="button" className="btn compact" onClick={() => copy(preview)}>
      <ShortPath path={preview} /> {t(copied === preview ? "wi.copied" : "wi.copyPath")}</button>}
  </>;
}

export function WorkItemPage({ ctx, taskId, linkedRun, workspaces, onChange, onRunning }: Props & {
  onRunning: (running: boolean) => void;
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
  const [dispatch, setDispatch] = useState<WorkItemDispatch | null>(null);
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
    if (!mounted.current) return;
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

  async function researchAgain(newGoal: string) {
    await perform(async () => {
      const work = await service.reviseWorkItemGoal({
        taskId, newGoal, workspaceId: item!.workspaceId, revisionNote: item!.nextStep,
      });
      const link = await startPlan(service, work, newGoal, {
        research: true, fresh: true, skills: !!plan!.options?.skills, examples: !!plan!.options?.examples,
      });
      if (mounted.current) navigate(link);
    });
  }

  const adopted = data?.verifications.find(v => v.runId === data.item.adoptedVerificationRunId);
  const attempt = linkedRun ? data?.runs.find(r => r.runId === linkedRun) : data?.runs[0];
  const receipt = attempt && data?.verifications.find(v => v.runId === attempt.runId);
  // An automatic repair can fail before producing a new candidate.
  const target = receipt ?? (attempt === data?.runs[0] ? data?.verifications[0] : undefined);
  const item = data?.item;
  const progress = attempt?.progress;
  const trial = attempt && data?.runs.find(r => r.progress?.trial === attempt.runId);
  const recovered = attempt && data?.runs.find(r => r.progress?.parent === attempt.runId);
  const active = data?.runs.find(r => ["active", "pending", "cancelling", "blocked"].includes(r.status));
  const planning = plan && ["active", "pending", "cancelling", "blocked"].includes(plan.status);
  const awaitingPlan = !!pendingPlan && !plan && endedPlan !== pendingPlan;
  const isRunning = !!(active || planning || awaitingPlan);
  useEffect(() => onRunning(isRunning), [isRunning, onRunning]);
  const planned = plan?.status === "completed" && !!plan.text && item?.repositoryRoot;
  const showReview = planned && !item?.verificationCommand && !draft;
  const showBrief = !isRunning && (draft || (!showReview && !item?.verificationCommand));
  const showAttempt = attempt && !draft && !showReview && !planning && !awaitingPlan;
  const showResult = showAttempt && (linkedRun || item?.verificationCommand);
  const retryable = attempt?.baseCommit && attempt.prompt && !isRunning;
  function launch(options: Pick<WorkItemDispatch, "feedbackRunId" | "resumeRunId" | "trialRunId" | "verificationCommand"> = {}) {
    const { resumeRunId, trialRunId, verificationCommand } = options;
    const request: WorkItemDispatch = { taskId, requestId: crypto.randomUUID(), ...options,
      approvedModel: item?.aeliaManaged ? "aelia" : "codex",
      ...(trialRunId && vision && { visionModel: vision }) };
    const verifyOnly = resumeRunId && (verificationCommand || progress?.stage === "candidate");
    const trialOnly = trialRunId || (resumeRunId && progress?.trial);
    if (!item?.aeliaManaged && !trialOnly && !verifyOnly) return setDispatch(request);
    void perform(async () => {
      await service.startWorkItem(request);
      followLatest();
    });
  }

  const planRunId = plan?.runId ?? pendingPlan;
  const composer = !!item?.verificationCommand && !draft && !showReview && !planning && !awaitingPlan;
  const runningId = active?.runId || planRunId;
  return <>
  <section className="wi-page" aria-label={t("wi.detail")}>
    {linkedRun && <Link className="btn compact" to={workItemLink(taskId)}>‹ {t("wi.allRounds")}</Link>}
    {error && <p role="alert">{error}</p>}
    {actionError && <p role="alert">{actionError}</p>}
    {!item && !error && <p role="status">{t("settings.loading")}</p>}
    {item && data && <>
      {!showReview && !showBrief && <header className="wi-minimal-head">
        <h2>{(plan?.prompt || item.goal || item.originalText).split("\n")[0]}</h2>
        {item.repositoryRoot && <WorkLocation path={item.repositoryRoot} />}
      </header>}
      {isRunning && <div className="wi-running-wave" role="status" aria-live="polite">
        <span className="wi-running-dot" aria-hidden="true" />
        <span>{active?.status === "cancelling" || plan?.status === "cancelling" ? t("wi.pausing")
          : active ? t(active.progress?.stage === "candidate" ? "wi.verifyNow" : "wi.implementing") : t("wi.planningNow")}</span>
        {runningId && <Elapsed key={runningId} ctx={ctx} sessionId={active?.sessionId || plan?.sessionId || item.sessionId} runId={runningId} />}
        {!composer && <button className="btn compact" type="button" disabled={busy || active?.status === "cancelling" || plan?.status === "cancelling"}
          onClick={() => void perform(() => active ? service.stopWorkItem({ taskId }) : service.cancelRun({
            sessionId: plan?.sessionId || item.sessionId, runId: planRunId!, requestedBy: service.identity.userId,
          }))}>{t("wi.pause")}</button>}
      </div>}
      {planRunId && !draft && (planning || awaitingPlan || plan?.status !== "completed") &&
        <WorkItemResult key={planRunId} ctx={ctx} onEnd={setEndedPlan} attempt={{ runId: planRunId, sessionId: plan?.sessionId || item.sessionId,
          status: plan?.status || "pending", updatedAt: item.updatedAt }} />}
      {showBrief && <>
        {plan && !draft && plan.status !== "completed" && <p role="status">{t(plan.status === "cancelled" ? "wi.paused" : "wi.planProblem")}</p>}
        <WorkBrief key={draft?.retry?.runId ?? plan?.runId ?? taskId} detail={data} workspaces={workspaces} ctx={ctx}
          retry={draft?.retry} improve={draft?.improve} onChange={refresh} close={draft ? () => setDraft(undefined) : undefined} />
      </>}
      {showReview && <Confirmation ctx={ctx} key={plan!.runId} detail={data} busy={busy}
        submit={confirm} research={researchAgain} edit={() => setDraft({})} />}
      {showResult && !linkedRun && data.runs.slice(1).reverse().map(round =>
        <EarlierRound key={round.runId} ctx={ctx} attempt={round} detail={data} />)}
      {showResult && attempt && <section key={attempt.runId} className="wi-attempt" aria-label={t("wi.result")}>
        {attempt.prompt && <RoundPrompt text={attempt.prompt} />}
        {active && active.runId !== attempt.runId && <Link to={workItemLink(taskId)}>{t("wi.working")}</Link>}
        <WorkItemResult ctx={ctx} attempt={attempt} root={item.repositoryRoot} exitCode={receipt?.exitCode}>
        {progress && <>
          {progress.error === "CODEX_QUOTA" && <p>{t("wi.retryAt")} {progress.retryAt || "—"}</p>}
          {recovered ? <Link to={workItemLink(taskId, recovered.runId)}>{t("wi.resumed")}</Link> :
            !receipt && !dispatch && item.verificationCommand &&
            ["failed","cancelled","timed_out"].includes(attempt.status) &&
            ["draft","interrupted","planned","candidate","trial","trial_paused"].includes(progress.stage) &&
            <button type="button" className="btn primary" disabled={busy || isRunning} onClick={() => launch({ resumeRunId: attempt.runId })}>
              {t(progress.trial ? "wi.trialContinue" : progress.stage === "candidate" ? "wi.recheck" : "wi.recover")}
            </button>}
        </>}
        {target && target.exitCode !== 0 && target === data.verifications[0] &&
          target.baseCommit === (adopted?.candidateCommit || item.baselineCommit) &&
          target.command === item.verificationCommand && !dispatch && item.verificationCommand &&
          <EditVerification command={item.verificationCommand} busy={busy || isRunning}
            submit={verificationCommand => launch({ resumeRunId: target.runId, verificationCommand })} />}
        {receipt && <>
          {receipt.exitCode !== 0 && progress?.canRework && !dispatch && !!item.verificationCommand &&
            <button className="btn secondary" disabled={busy || isRunning} type="button" onClick={() => launch({ feedbackRunId: receipt.runId })}>{t("wi.rework")}</button>}
          {receipt.exitCode === 0 && <div className="wi-actions">
            <VersionActions ctx={ctx} item={item} runId={receipt.runId} disabled={busy || isRunning} perform={perform} />
            <button className="btn secondary" type="button" disabled={busy || isRunning} onClick={() => setDraft({ improve: attempt })}>{t("wi.replan")}</button>
          </div>}
        </>}
        </WorkItemResult>
      </section>}
      {item.verificationCommand && !draft && !isRunning && !dispatch && <div className="wi-actions">
        {retryable && <button type="button" className="btn secondary" disabled={busy} onClick={() => setDraft({ retry: attempt })}>{t("wi.redo")}</button>}
        {receipt?.exitCode !== 0 && <button type="button" className="btn secondary" disabled={busy} onClick={() => setDraft({})}>{t("wi.replan")}</button>}
        {(!attempt || dispatchFailed) && <button type="button" className="btn primary" disabled={busy} onClick={() => launch()}>{t(item.aeliaManaged ? "wi.delegate" : "wi.dispatch")}</button>}
      </div>}
      {dispatch && item.verificationCommand && <section className="wi-version">
        <div><CodexSelection ctx={ctx} /><p>{t("wi.quota")}</p>
          {dispatch.feedbackRunId && <p>{t("wi.rework")} · {dispatch.feedbackRunId}</p>}
          <button className="btn secondary" type="button" disabled={busy} onClick={() => setDispatch(null)}>{t("common.cancel")}</button>
          <button className="btn primary" type="button" disabled={busy} onClick={() => void perform(async () => {
            await service.startWorkItem(dispatch);
            followLatest();
          })}>{t("wi.authorize")}</button>
        </div>
      </section>}
      <details className="wi-advanced-fold" open={!!linkedRun || undefined}>
        <summary>{t("wi.projectInfo")}</summary>
        <div className="wi-advanced-inner">
          <blockquote aria-label={t("wi.original")}>{item.originalText}</blockquote>
          <NextStep item={item} busy={busy} perform={perform} ctx={ctx} />
          {plan?.text.trim() && <details><summary>{t("wi.planRun")}</summary><MarkdownText text={plan.text} /></details>}
          {data.delivery?.reportText.trim() && <details><summary>{t("wi.deliveryReport")}</summary><MarkdownText text={data.delivery.reportText} /></details>}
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
            {progress.plan && <details><summary>{t("wi.plan")}</summary><MarkdownText text={progress.plan} /></details>}
            {progress.commit && <code>{progress.commit}</code>}
            {progress.files.length > 0 && <ul>{progress.files.map(path => <li key={path}><ShortPath path={path} /></li>)}</ul>}
            {progress.report && <details><summary>{t("wi.trialReport")}</summary><MarkdownText text={progress.report} /></details>}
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
                onClick={() => launch({ trialRunId: attempt.runId })}>{t(item.aeliaManaged ? "wi.managedTrial" : "wi.trial")}</button></>)}
        </div>
      </details>
    </>}
  </section>
  {composer && data && <ContinueWork ctx={ctx} data={data} busy={busy || !!dispatch} running={isRunning}
    perform={perform} followLatest={followLatest} />}
  </>;
}
