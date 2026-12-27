import { useEffect, useState } from "react";
import { DOCUMENT_FILE, MEDIA_FILE } from "../../app/artifactLinks";
import { t } from "../../app/i18n";
import type { RunCtx } from "../../app/runCtx";
import { RunEvidence } from "../../app/WorkspaceThread";
import { readAllEvents } from "../../features/runs/runHistory";
import { toRunView } from "../../service/viewMapper";
import type { RunView } from "../../types";
import type { RunEvent, WorkItemAttempt } from "../../types/service";

/** The selected attempt owns the event cursor, including when two attempts share a session. */
export default function WorkItemResult({ ctx, attempt, onEnd }: { ctx: RunCtx; attempt: WorkItemAttempt; onEnd?: (id: string) => void }) {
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
        if (["completed", "failed", "cancelled", "timed_out"].includes(snapshot.status)) {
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
  const activity = view?.events.flatMap(({ eventType, payload }) => {
    if (!payload) return [];
    if (eventType === "project.preparing") return [t("wi.collecting")];
    if (eventType === "project.designing") return [payload.preparation_note, t("wi.designing")];
    if (eventType === "project.assignment") return [payload.reason];
    if (eventType === "project.progress" && payload.stage === "candidate") return [t("wi.verifyNow")];
    if (eventType !== "codex_event") return [];
    const item = payload.item as { type: string; text?: string; command?: string } | undefined;
    if (payload.type === "item.completed" && item?.type === "agent_message") return [item.text];
    if (payload.type === "item.started" && item?.type === "command_execution") return [item.command];
    return [];
  }).filter((line): line is string => typeof line === "string" && !!line).slice(-5) ?? [];
  const exit = view?.events.find((e) => e.eventType === "codex_event" && e.payload?.type === "process.exited");
  return <div className="wi-evidence">
    {error && <p role="alert">{error}</p>}
    {view && <>
      {activity.length > 0 && <ol className="wi-activity" aria-live="polite">
        {activity.map((line, i) => <li key={i}>{line}</li>)}
      </ol>}
      {assignment && <details className="ev-block">
        <summary>{t("wi.plan")} · {String(assignment.reason)}</summary>
        <pre>{String(assignment.brief)}{"\n\n"}{String(assignment.plan)}</pre>
      </details>}
      {exit && <p>{t("wi.executor-exit", { code: String(exit.payload?.exit_code) })}</p>}
      {view.failure && <p className="ws-task-fail">{view.failure.code} · {view.failure.message}</p>}
      <RunEvidence run={view} />
      {view.output?.text && (view.failure ? <p className="wi-activity">{view.output.text}</p> : <details className="ev-block"><summary>{t("wi.output")}</summary><pre>{view.output.text}</pre></details>)}
      <div className="wi-actions">
        {view.originPlanet === "mars" && <button className="btn compact" type="button"
          onClick={() => ctx.openRun(runId, sessionId, { planet: "mars" })}>{t("wi.open-mars")}</button>}
        {view.artifacts.map((artifact) => {
          const name = artifact.workspacePath || artifact.path;
          const planet = DOCUMENT_FILE.test(name) ? "venus" : MEDIA_FILE.test(name) ? "neptune" : null;
          return planet ? <button className="btn compact" key={artifact.artifactId} type="button"
            onClick={() => ctx.openRun(runId, sessionId, { planet, artifactId: artifact.artifactId })}>
            {name} ↗ {planet === "venus" ? "Venus" : "Neptune"}
          </button> : <span key={artifact.artifactId}>{name}</span>;
        })}
      </div>
    </>}
  </div>;
}
