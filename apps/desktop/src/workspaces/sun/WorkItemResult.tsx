import { LastUpdate } from "./LastUpdate";
import { stageLabel } from "./workItemStatus";
import { useEffect, useState, type ReactNode } from "react";
import { DOCUMENT_FILE, MEDIA_FILE } from "../../app/artifactLinks";
import { t } from "../../app/i18n";
import type { RunCtx } from "../../app/runCtx";
import { MarkdownText, ShortPath, statusLabel } from "../../app/ui";
import { RunEvidence } from "../../app/WorkspaceThread";
import { readAllEvents } from "../../features/runs/runHistory";
import { mapArtifacts, toRunView } from "../../service/viewMapper";
import type { RunView } from "../../types";
import type { RunEvent, WorkItemAttempt, WorkItemVerification } from "../../types/service";

const terminal = ["completed", "failed", "cancelled", "timed_out"];

interface Command { command: string; exit_code?: number }

function timeline(events: RunView["events"], outputText?: string) {
  const rows: (string | Command[])[] = [];
  const partial = new Map<string, string>();
  const seen = new Set<string>();
  const commands = new Map<string, Command>();
  function report(value: unknown) {
    const text = typeof value === "string" && value.trim();
    if (!text || seen.has(text)) return;
    seen.add(text);
    rows.push(text);
  }
  for (const { eventType, payload } of events) {
    if (!payload) continue;
    if (eventType === "project.triaging") report(t("wi.triaging"));
    if (eventType === "project.research_plan") report(t("wi.researchBrief", { topic: String(payload.public_topic ?? "") }));
    if (eventType === "project.research_rework") report(t("wi.researchRework", {
      attempt: Number(payload.attempt ?? 1), reason: String(payload.reason ?? ""),
    }));
    if (eventType === "project.preparing") report(t("wi.collecting"));
    if (eventType === "project.research_round") report(t("wi.roundSummary", {
      round: Number(payload.round), facts: Number(payload.facts_count), gaps: Number(payload.gaps_count),
    }));
    if (eventType === "project.research") report(t("wi.materialsReady"));
    if (eventType === "project.designing") {
      report(payload.preparation_note);
      report(t("wi.designing"));
    }
    if (eventType === "project.assignment") report(payload.reason);
    if (eventType === "project.progress") {
      report(payload.message || payload.detail || stageLabel(String(payload.stage), payload.command as string | undefined));
    }
    if (eventType !== "codex_event") continue;
    const item = payload.item as { type: string; id?: string; text?: string; command?: string; exit_code?: number } | undefined;
    if (payload.type === "item.agentMessage.delta") {
      const id = String(payload.item_id);
      partial.set(id, (partial.get(id) ?? "") + String(payload.message));
    }
    if (payload.type === "item.completed" && item?.type === "agent_message") {
      if (item.id) partial.delete(item.id);
      const text = item.text?.trim();
      if (text && !outputText?.includes(text)) report(text);
    }
    if (item?.type !== "command_execution") continue;
    const last = rows.at(-1);
    const existing = item.id ? commands.get(item.id) : Array.isArray(last) && last.find(c => c.command === item.command);
    if (existing) {
      if (item.exit_code != null) existing.exit_code = item.exit_code;
    } else if (item.command?.trim()) {
      const entry = { command: item.command, exit_code: item.exit_code };
      if (item.id) commands.set(item.id, entry);
      if (Array.isArray(last)) last.push(entry);
      else rows.push([entry]);
    }
  }
  if (!outputText) partial.forEach(report);
  return rows;
}

export const mini = import.meta.env.MODE === "mini";

export function WorkLocation({ path }: { path: string }) {
  return <small className="wi-root"><span className="wi-machine">{mini ? "Mac mini" : t("wi.localMachine")}</span>
    {path && <ShortPath path={path} />}
  </small>;
}

const VISUAL_SLOTS = [
  { role: "before_initial", file: "before-initial.png", col: "before", row: "initial" },
  { role: "after_initial", file: "after-initial.png", col: "after", row: "initial" },
  { role: "before_middle", file: "before-middle.png", col: "before", row: "middle" },
  { role: "after_middle", file: "after-middle.png", col: "after", row: "middle" },
  { role: "before_active", file: "before-active.png", col: "before", row: "active" },
  { role: "after_active", file: "after-active.png", col: "after", row: "active" },
] as const;

function VisualComparison({ ctx, reviewRun }: { ctx: RunCtx; reviewRun: WorkItemAttempt }) {
  const { service } = ctx;
  const [images, setImages] = useState<Record<string, string>>({});
  const [summary, setSummary] = useState("");
  const [expanded, setExpanded] = useState("");
  useEffect(() => {
    let alive = true;
    setImages({});
    setSummary("");
    const req = { runId: reviewRun.runId, sessionId: reviewRun.sessionId };
    void service.getRun(req).then(snap => {
      if (alive && snap.output?.text) setSummary(snap.output.text);
    }, () => {});
    void service.listArtifacts(req).then(async list => {
      const next: Record<string, string> = {};
      for (const slot of VISUAL_SLOTS) {
        const match = list.find(a =>
          a.artifactId.startsWith(`visual-${slot.role}-`) || (a.reference || a.artifactId).endsWith(slot.file),
        );
        if (!match) continue;
        try {
          const preview = await service.readArtifactPreview({ ...req, artifactId: match.artifactId });
          if (preview.result === "ok" && preview.dataB64 && preview.mime) {
            next[slot.file] = `data:${preview.mime};base64,${preview.dataB64}`;
          }
        } catch { /* ignore unavailable preview */ }
      }
      if (alive) setImages(next);
    }, () => {});
    return () => { alive = false; };
  }, [service, reviewRun.runId, reviewRun.sessionId, reviewRun.status]);

  const hasAnyImage = VISUAL_SLOTS.some(s => images[s.file]);
  if (!hasAnyImage && !summary && !reviewRun.progress?.detail) return null;
  const decision = reviewRun.progress?.visualDecision;
  const badgeKey = decision === "uncovered" ? "wi.visualUncovered"
    : decision === "fix" ? "wi.visualFix"
    : decision === "pass" && reviewRun.status === "completed" ? "wi.visualPass" : "wi.visualSkipped";
  return <section className="wi-visual-compare" aria-label={t("wi.visualCompare")}>
    <header className="wi-visual-head">
      <strong>{t("wi.visualCompare")}</strong>
      <span className="wi-delivery-badge" data-status={reviewRun.status}>{t(badgeKey)}</span>
    </header>
    {hasAnyImage && <div className="wi-visual-grid">
      {VISUAL_SLOTS.map(slot => images[slot.file] ? <figure key={slot.file} className="wi-visual-cell">
        <figcaption>{t(slot.col === "before" ? "wi.visualBefore" : "wi.visualAfter")} · {t(slot.row === "initial" ? "wi.visualInitial" : slot.row === "middle" ? "wi.visualMiddle" : "wi.visualActive")}</figcaption>
        <img src={images[slot.file]} alt={`${slot.col}-${slot.row}`}
          className={expanded === slot.file ? "is-expanded" : undefined}
          onClick={() => setExpanded(cur => cur === slot.file ? "" : slot.file)} />
      </figure> : null)}
    </div>}
    {(summary || reviewRun.progress?.detail) && <div className="wi-visual-summary">
      <MarkdownText text={summary || reviewRun.progress?.detail || ""} />
    </div>}
  </section>;
}

/** The selected attempt owns the event cursor, including when two attempts share a session. */
export default function WorkItemResult({ ctx, attempt, onEnd, onStage, receipt, root, adopted, visualReview, children }: { root?: string; adopted?: boolean; visualReview?: WorkItemAttempt; children?: ReactNode; receipt?: WorkItemVerification; ctx: RunCtx; attempt: WorkItemAttempt; onStage?: (stage: string) => void; onEnd?: (id: string) => void }) {
  const { service } = ctx;
  const { runId, sessionId } = attempt;
  const [view, setView] = useState<RunView | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let current = true;
    let timer: ReturnType<typeof setTimeout>;
    const events: RunEvent[] = [];
    let artifactRead = 0;
    async function read() {
      try {
        const request = { runId, sessionId };
        const snapshot = await service.getRun(request);
        const page = await readAllEvents(service, request, events.at(-1)?.sequenceNumber ?? -1);
        if (!current) return;
        events.push(...page);
        const next = toRunView(snapshot, snapshot.artifacts ?? [], events);
        setView(previous => ({ ...next, artifacts: snapshot.artifacts ? next.artifacts : previous?.artifacts ?? [] }));
        const stage = page.filter(event => event.eventType === "project.progress").at(-1)?.payload.stage;
        if (typeof stage === "string") onStage?.(stage);
        const readId = ++artifactRead;
        void service.listArtifacts(request).then(items => {
          if (current && readId === artifactRead) {
            const artifacts = mapArtifacts(items);
            setView(v => v && { ...v, artifacts, artifactsUnavailable: false });
          }
        }, () => {
          if (current && readId === artifactRead) setView(v => v && { ...v, artifactsUnavailable: true });
        });
        setError("");
        if (terminal.includes(snapshot.status)) {
          onEnd?.(runId);
          return;
        }
      } catch (reason) {
        if (!current) return;
        setError(reason instanceof Error ? reason.message : String(reason));
      }
      timer = setTimeout(read, 2400);
    }
    void read();
    return () => { current = false; clearTimeout(timer); };
  }, [service, runId, sessionId, onEnd, onStage]);

  const assignment = view?.events.find(e => e.eventType === "project.assignment")?.payload;
  const ended = view && terminal.includes(view.status);
  const awaitingReply = attempt.progress?.stage === "awaiting_reply";
  const activity = timeline(view?.events ?? [], ended ? view.output?.text : undefined);
  const exit = view?.events.find((e) => e.eventType === "codex_event" && e.payload?.type === "process.exited");
  return <div className="wi-evidence">
    {error && <p role="alert">{t("wi.connectionLost")} · {error}</p>}
    {view && <>
      {!ended && view.status !== "blocked" && <LastUpdate run={view} />}
      {!ended && attempt.progress?.commit && <p className="omni-feedback">
        <code>{attempt.progress.commit.slice(0, 8)}</code> · {t("wi.changedCount", { n: attempt.progress.files.length })}
      </p>}
      {activity.length > 0 && <ol className="wi-activity" aria-live="polite">
        {activity.map((line, i) => <li key={i}>
          {typeof line === "string" ? <MarkdownText text={line} /> : <details className="wi-commands">
            <summary><span>{t("wi.commands", { n: line.length })}</span>
              {line.some(c => c.exit_code) && <strong> · {t("wi.failedCommands", { n: line.filter(c => c.exit_code).length })}</strong>}
            </summary>
            {line.map((cmd, index) => <pre key={index}>{cmd.command}{cmd.exit_code != null && " · exit " + cmd.exit_code}</pre>)}
          </details>}
        </li>)}
      </ol>}
      {assignment && <details className="ev-block">
        <summary>{t("wi.plan")}</summary>
        <MarkdownText text={String(assignment.brief ?? "")} />
        <MarkdownText text={String(assignment.plan ?? "")} />
      </details>}
      {!!exit?.payload?.exit_code && <small>{t("wi.executor-exit", { code: String(exit.payload?.exit_code) })}</small>}
      {ended && <section className="wi-delivery-card" aria-label={t("wi.deliveryCard")}>
        <header className="wi-delivery-top">
          <strong>{t("wi.deliveryCard")}</strong>
          <div className="wi-delivery-meta">
            {receipt?.exitCode === 0 && typeof adopted === "boolean" && <span className="wi-delivery-adopt" data-adopted={String(adopted)}>
              {t(adopted ? "wi.appliedToFolder" : "wi.unadopted")}
            </span>}
            <span className="wi-delivery-badge" data-status={awaitingReply ? "awaiting_reply" : view.status}>
              {awaitingReply ? t("wi.awaitingReply") : view.status === "cancelled" ? t("wi.stopped") : <>
                {view.status === "completed" ? "✓" : "✕"} {t("wi.ended")} ·
                <span>{!receipt ? statusLabel(view.status) : t(!receipt.command ? "wi.manual" : receipt.exitCode === 0 ? "wi.passed" : "wi.failed")}</span>
              </>}
            </span>
          </div>
        </header>
        <div className="wi-delivery-body">
          {root && <WorkLocation path={root} />}
          {view.failure && <small>{view.failure.code}</small>}
          <MarkdownText text={view.output?.text || attempt.progress?.detail || view.failure?.message || ""} />
          {visualReview && <VisualComparison ctx={ctx} reviewRun={visualReview} />}
        </div>
        {children && <footer className="wi-delivery-actions">{children}</footer>}
      </section>}
      {view.artifactsUnavailable && <small role="status">{t("wi.artifactError")}</small>}
      <RunEvidence run={view} />
      <div className="wi-actions">
        {view.originPlanet === "mars" && <button className="btn compact" type="button"
          onClick={() => ctx.openRun(runId, sessionId, { planet: "mars" })}>{t("wi.open-mars")}</button>}
        {view.artifacts.map((artifact) => {
          const name = artifact.workspacePath || artifact.path;
          const planet = DOCUMENT_FILE.test(name) ? "venus" : MEDIA_FILE.test(name) ? "neptune" : null;
          return planet ? <button className="btn compact" key={artifact.artifactId} type="button"
            onClick={() => ctx.openRun(runId, sessionId, { planet, artifactId: artifact.artifactId })}>
            <ShortPath path={name} /> ↗ {planet === "venus" ? "Venus" : "Neptune"}
          </button> : <span key={artifact.artifactId}><ShortPath path={name} /></span>;
        })}
      </div>
    </>}
  </div>;
}
