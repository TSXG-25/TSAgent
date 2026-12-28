import { useEffect, useState, type ReactNode } from "react";
import { DOCUMENT_FILE, MEDIA_FILE } from "../../app/artifactLinks";
import { t } from "../../app/i18n";
import type { RunCtx } from "../../app/runCtx";
import { MarkdownText, ShortPath, statusLabel } from "../../app/ui";
import { RunEvidence } from "../../app/WorkspaceThread";
import { readAllEvents } from "../../features/runs/runHistory";
import { toRunView } from "../../service/viewMapper";
import type { RunView } from "../../types";
import type { RunEvent, WorkItemAttempt } from "../../types/service";

const terminal = ["completed", "failed", "cancelled", "timed_out"];

interface Command { command: string; exit_code?: number }

function timeline(events: RunView["events"], outputText?: string) {
  const rows: (string | Command[])[] = [];
  const seen = new Set<string>();
  const commands = new Map<string, Command>();
  const stages: Record<string, string> = {
    prepared: t("wi.prepared"), planned: t("wi.planned"), coding: t("wi.implementing"),
    draft: t("wi.draftSaved"), candidate: t("wi.verifyNow"), trial: t("wi.playing"),
    review: t("wi.reviewing"), interrupted: t("wi.stopped"), trial_paused: t("wi.stopped"),
  };
  function report(value: unknown) {
    const text = typeof value === "string" && value.trim();
    if (!text || seen.has(text)) return;
    seen.add(text);
    rows.push(text);
  }
  for (const { eventType, payload } of events) {
    if (!payload) continue;
    if (eventType === "project.preparing") report(t("wi.collecting"));
    if (eventType === "project.designing") {
      report(payload.preparation_note);
      report(t("wi.designing"));
    }
    if (eventType === "project.assignment") report(payload.reason);
    if (eventType === "project.progress") report(payload.message || payload.detail || stages[String(payload.stage)] || payload.stage);
    if (eventType !== "codex_event") continue;
    const item = payload.item as { type: string; id?: string; text?: string; command?: string; exit_code?: number } | undefined;
    if (payload.type === "item.completed" && item?.type === "agent_message") {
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
  return rows;
}

export const mini = import.meta.env.MODE === "mini";

export function WorkLocation({ path }: { path: string }) {
  return <small className="wi-root"><span className="wi-machine">{mini ? "Mac mini" : t("wi.localMachine")}</span>
    {path && <ShortPath path={path} />}
  </small>;
}

/** The selected attempt owns the event cursor, including when two attempts share a session. */
export default function WorkItemResult({ ctx, attempt, onEnd, exitCode, root, children }: { root?: string; children?: ReactNode; exitCode?: number; ctx: RunCtx; attempt: WorkItemAttempt; onEnd?: (id: string) => void }) {
  const { service } = ctx;
  const { runId, sessionId } = attempt;
  const [view, setView] = useState<RunView | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let current = true;
    let timer: ReturnType<typeof setTimeout>;
    const events: RunEvent[] = [];
    async function read() {
      try {
        const request = { runId, sessionId };
        const snapshot = await service.getRun(request);
        const [artifacts, page] = await Promise.all([
          service.listArtifacts(request), readAllEvents(service, request, events.at(-1)?.sequenceNumber ?? -1),
        ]);
        if (!current) return;
        events.push(...page);
        setView(toRunView(snapshot, artifacts, events));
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
  }, [service, runId, sessionId, onEnd]);

  const assignment = view?.events.find(e => e.eventType === "project.assignment")?.payload;
  const ended = view && terminal.includes(view.status);
  const activity = timeline(view?.events ?? [], ended ? view.output?.text : undefined);
  const exit = view?.events.find((e) => e.eventType === "codex_event" && e.payload?.type === "process.exited");
  return <div className="wi-evidence">
    {error && <p role="alert">{error}</p>}
    {view && <>
      {activity.length > 0 && <ol className="wi-activity" aria-live="polite">
        {activity.map((line, i) => <li key={i}>
          {typeof line === "string" ? <MarkdownText text={line} /> : <details className="wi-commands">
            <summary>{t("wi.commands", { n: line.length })}</summary>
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
          <span className="wi-delivery-badge" data-status={view.status}>
            {view.status === "cancelled" ? t("wi.stopped") : <>
              {view.status === "completed" ? "✓" : "✕"} {t("wi.ended")} ·
              <span>{exitCode == null ? statusLabel(view.status) : t(exitCode === 0 ? "wi.passed" : "wi.failed")}</span>
            </>}
          </span>
        </header>
        <div className="wi-delivery-body">
          {root && <WorkLocation path={root} />}
          {view.failure && <small>{view.failure.code}</small>}
          <MarkdownText text={view.output?.text || attempt.progress?.detail || view.failure?.message || ""} />
        </div>
        {children && <footer className="wi-delivery-actions">{children}</footer>}
      </section>}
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
