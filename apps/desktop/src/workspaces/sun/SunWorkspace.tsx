import { useCallback, useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { SCENES } from "../../app/scenes";
import { WorkspaceFrame } from "../../design-system/WorkspaceFrame";
import { t } from "../../app/i18n";
import type { RunCtx } from "../../app/runCtx";
import type { WorkspaceSummary } from "../../types/service";
import SessionRail from "./SessionRail";
import RunThread from "./RunThread";
import PendingPanel from "./PendingPanel";
import { WorkBrief, WorkItemList, WorkItemPage } from "./WorkItems";
import { useSunSessions } from "./useSunSessions";
import { useInboxQuery } from "./useInboxQuery";
import { isWorkItemSession } from "../../app/sessionWorkspace";
import "./Chat.css";

function OmniTabs({ chat, count = 0 }: { chat: boolean; count?: number }) {
  return <nav className="wi-tabs" aria-label={t("wi.omni-views")}>
    <Link to="/w/sun" aria-current={!chat ? "page" : undefined}>Work{count > 0 && <small aria-label={t("wi.awaitDecision")}> · {count}</small>}</Link>
    <Link to="/w/sun?tab=chat" aria-current={chat ? "page" : undefined}>Chat</Link>
  </nav>;
}

function Chat({ ctx }: { ctx: RunCtx }) {
  const { service, sessionId } = ctx;
  const query = useCallback(() => service.listPendingItems({ sessionId }), [service, sessionId]);
  const { data } = useInboxQuery(query, 10_000, 0);
  const pending = new Set(data?.map(item => item.taskId).filter(Boolean));
  for (const run of ctx.runs) {
    if (run.status === "blocked" && run.taskId && isWorkItemSession(run.sessionId)) pending.add(run.taskId);
  }
  const { sessions, refresh, newSession, titleOf, viewRun } = useSunSessions(ctx);
  return <>
    <SessionRail ctx={ctx} sessions={sessions} titleOf={titleOf}
      onNewSession={newSession} onSessionsChanged={refresh} />
    <main className="omni-col omni-chat">
      <OmniTabs chat count={pending.size} />
      <RunThread key={ctx.sessionId} ctx={ctx} viewRun={viewRun} />
    </main>
  </>;
}

function Work({ ctx, taskId, attempt }: { ctx: RunCtx; taskId: string | null; attempt: string | null }) {
  const [running, setRunning] = useState("");
  const [revision, setRevision] = useState(0);
  const [workspaces, setWorkspaces] = useState<WorkspaceSummary[]>([]);
  const { service, sessionId } = ctx;
  useEffect(() => {
    let current = true;
    void service.listWorkspaces({ sessionId }).then(
      (next) => { if (current) setWorkspaces(next); },
      (error) => { if (current) ctx.reportError(error); },
    );
    return () => { current = false; };
  }, [service, sessionId, taskId]);
  const onChange = () => setRevision((n) => n + 1);
  return <>
    <WorkItemList ctx={ctx} selected={taskId} running={running} revision={revision} onChange={onChange} />
    <main className="omni-col omni-work">
      <OmniTabs chat={false} />
      <div className="omni-notices"><PendingPanel ctx={ctx} revision={revision} compact={!!taskId} currentTaskId={taskId} /></div>
      {taskId
        ? <WorkItemPage key={taskId} ctx={ctx} taskId={taskId} linkedRun={attempt} onRunning={setRunning} workspaces={workspaces} onChange={onChange} />
        : <section className="wi-page"><WorkBrief ctx={ctx} workspaces={workspaces} onChange={onChange} /></section>}
    </main>
  </>;
}

export default function SunWorkspace({ ctx }: { ctx: RunCtx }) {
  const [query] = useSearchParams();
  const taskId = query.get("new") === "work" ? null : query.get("item");
  useEffect(() => { void ctx.controller.loadTenantCatalog(); }, [ctx.controller]);
  return <WorkspaceFrame scene={SCENES[0]}>
    <div className="omni3">
      {!taskId && query.get("tab") === "chat"
        ? <Chat ctx={ctx} />
        : <Work ctx={ctx} taskId={taskId} attempt={query.get("attempt")} />}
    </div>
  </WorkspaceFrame>;
}
