import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties, type FormEvent } from "react";
import { Routes, Route, useNavigate, useLocation } from "react-router-dom";
import type { ServiceErrorDTO } from "./types/service";
import { createAgentServiceClient } from "./service/clientFactory";
import { RunController, type RunControllerState } from "./features/runs/runController";
import MissionControl from "./components/MissionControl";
import WorkspaceHost from "./app/WorkspaceHost";
import GlobalSettings from "./app/GlobalSettings";
import { submitToPlanet } from "./app/delegate";
import TaskTray from "./app/TaskTray";
import GlobalChat from "./app/GlobalChat";
import Launcher from "./app/Launcher";
import PlanetSwitcher from "./app/PlanetSwitcher";
import { draftKey, useDraft, clearDraftIfUnchanged } from "./app/draftStore";
import { loadPlanetSessions, savePlanetSessions } from "./app/workstationScopes";
import { isChatSession, isWorkItemSession, workItemTaskId } from "./app/sessionWorkspace";
import { workItemLink } from "./app/artifactLinks";
import { selectWorkspaceRun } from "./app/workspaceSelection";
import { t, tk, useLang } from "./app/i18n";
import { resolveScene } from "./app/scenes";
import type { RunCtx } from "./app/runCtx";
import { Icon, statusLabel, toServiceError } from "./app/ui";
import "./styles.css";

function App() {
  const service = useMemo(() => createAgentServiceClient(), []);
  const controller = useMemo(() => new RunController(service), [service]);
  const mini = import.meta.env.MODE === "mini";
  const runtimeLabel = mini ? "Mac mini · SSH" : service.mode === "local" ? "Local AgentService" : "Mock AgentService";
  const navigate = useNavigate();
  const location = useLocation();
  const sceneId = location.pathname.startsWith("/w/") ? location.pathname.slice(3) : null;
  const scene = resolveScene(sceneId ?? undefined);

  const [controllerState, setControllerState] = useState<RunControllerState>(() => controller.getState());
  const runs = controllerState.runs;
  const [latency, setLatency] = useState<number | null>(null);
  useEffect(() => {
    let dead = false;
    const ping = async () => {
      const t0 = performance.now();
      try {
        await service.getSettings({ sessionId: service.identity.sessionId });
        if (!dead) setLatency(Math.round(performance.now() - t0));
      } catch { if (!dead) setLatency(null); }
    };
    void ping();
    const t = setInterval(() => void ping(), 30_000);
    return () => { dead = true; clearInterval(t); };
  }, [service]);
  const runningCount = runs.filter((r) => r.status === "active").length;
  const activeRunId = controllerState.activeRunId;
  // Per-workstation scope map — each planet owns an independently persisted
  // current session (durable `planet` claim on the session head). The base
  // ctx session is Sun/Omni's own scope.
  const [planetSessions, setPlanetSessions] = useState<Record<string, string>>(() => ({
    sun: service.identity.sessionId,
    ...loadPlanetSessions(service.identity.tenantId, service.identity.userId),
  }));
  const sessionId = planetSessions.sun ?? service.identity.sessionId;
  const planetSessionsRef = useRef(planetSessions);
  planetSessionsRef.current = planetSessions;
  const ensureInflight = useRef(new Map<string, Promise<string>>());
  useEffect(() => {
    savePlanetSessions(service.identity.tenantId, service.identity.userId, planetSessions);
  }, [planetSessions, service]);
  // One subscription at the root — language changes re-render the whole
  // tree so every t() call site sees the new locale.
  const lang = useLang();
  useEffect(() => { document.documentElement.lang = lang === "zh" ? "zh-CN" : "en"; }, [lang]);
  const target = scene?.id ?? "sun";
  const targetSession = planetSessions[target];
  const requestDraftKey = draftKey(service.identity.tenantId, targetSession ?? "", target);
  const [requestDraftState, setRequestDraftState] = useDraft(requestDraftKey);
  const requestDraft = requestDraftState.text;
  const setRequestDraft = (value: string) => setRequestDraftState({ ...requestDraftState, text: value });
  const [modal, setModal] = useState<"settings" | "task" | "launcher" | null>(null);
  const previousFocus = useRef<HTMLElement | null>(null);
  function openModal(kind: "settings" | "task" | "launcher") {
    if (kind === "task" && target === "sun") {
      setModal(null);
      navigate("/w/sun?new=work");
      return;
    }
    previousFocus.current = document.activeElement as HTMLElement;
    setModal(kind);
  }
  useLayoutEffect(() => {
    if (!modal) {
      previousFocus.current?.focus({ preventScroll: true });
      previousFocus.current = null;
    }
  }, [modal]);
  const [isTaskTrayOpen, setIsTaskTrayOpen] = useState(false);
  const [isChatOpen, setIsChatOpen] = useState(false);
  const [chatInstant, setChatInstant] = useState(false);
  const [serviceError, setServiceError] = useState<ServiceErrorDTO | null>(null);
  // Stable identity — consumers may list it in effect/callback deps.
  const reportError = useCallback((error: unknown) => setServiceError(toServiceError(error)), []);
  const isResuming = controllerState.operationState === "resuming";
  const isCancelling = controllerState.operationState === "cancelling";

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.isComposing) return;
      if (modal) {
        if (event.key === "Escape" || (modal === "launcher" && (event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k")) {
          event.preventDefault();
          setModal(null);
        }
        return;
      }
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        openModal("launcher");
      } else if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "n") {
        event.preventDefault();
        openModal("task");
      } else if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "l") {
        event.preventDefault();
        if (target === "sun") navigate("/w/sun?tab=chat");
        else {
          setChatInstant(true);
          setIsChatOpen((v) => !v);
        }
      } else if (event.key === "Escape") {
        setIsChatOpen(false);
        setIsTaskTrayOpen(false);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [modal, target, navigate]);

  function selectSessionFor(planet: string, id: string) {
    if (planet === "sun" && isWorkItemSession(id)) return;
    // Claims an unclaimed session; a foreign-owned one keeps its owner
    // (first claim wins in the store) and is only viewed here.
    void service.createSession({
      sessionId: id,
      planet,
    }).then(() => {
      setPlanetSessions((m) => ({ ...m, [planet]: id }));
      void controller.loadScope(id);
    }).catch((error) => setServiceError(toServiceError(error)));
  }

  function ensurePlanet(planet: string): Promise<string> {
    const existing = planetSessionsRef.current[planet];
    if (existing) {
      void controller.loadScope(existing);
      return Promise.resolve(existing);
    }
    let pending = ensureInflight.current.get(planet);
    if (!pending) {
      pending = (async () => {
        const sid = `session-${planet}-${crypto.randomUUID().slice(0, 8)}`;
        await service.createSession({
          sessionId: sid,
          planet,
        });
        setPlanetSessions((m) => (m[planet] ? m : { ...m, [planet]: sid }));
        void controller.loadScope(sid);
        return sid;
      })().finally(() => ensureInflight.current.delete(planet));
      ensureInflight.current.set(planet, pending);
    }
    return pending;
  }

  useEffect(() => {
    const unsubscribe = controller.subscribe(setControllerState);
    // Claim Sun's bootstrap session, then hydrate every known scope — each
    // loadScope only touches its own session's catalog entries.
    let disposed = false;
    if (isWorkItemSession(sessionId)) {
      void service.listSessions({}).then(sessions => {
        if (disposed) return;
        const recent = sessions.filter(isChatSession).sort((a, b) =>
          (b.latestUpdatedAt || b.createdAt).localeCompare(a.latestUpdatedAt || a.createdAt))[0];
        selectSessionFor("sun", recent?.sessionId ?? "session-sun-" + crypto.randomUUID());
      }).catch(error => setServiceError(toServiceError(error)));
    } else {
      void service.createSession({ sessionId, planet: "sun" }).catch(error => setServiceError(toServiceError(error)));
      void controller.loadScope(sessionId);
    }
    for (const [planet, sid] of Object.entries(planetSessionsRef.current)) {
      if (planet !== "sun") void controller.loadScope(sid);
    }
    return () => {
      disposed = true;
      unsubscribe();
      controller.dispose();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- boot once per client
  }, [controller]);

  const activeRun = runs.find((run) => run.runId === activeRunId) ?? runs[0];

  const visibleServiceError = serviceError ?? controllerState.error;

  if (isWorkItemSession(sessionId) || (controllerState.isInitializing && !activeRun)) {
    return (
      <div className="app-loading">
        <div>{visibleServiceError ? `${visibleServiceError.code}: ${visibleServiceError.message}` : t("app.connecting", { runtime: runtimeLabel })}</div>
      </div>
    );
  }

  const workflow = activeRun?.workflows.find((item) => item.workflowId === activeRun.activeWorkflowId) ?? activeRun?.workflows[0] ?? null;
  const canResume = activeRun?.status === "blocked" && activeRun.resume?.outcome === "ready";
  const canCancel = activeRun?.status === "active";

  function selectRun(runId: string) {
    if (!runs.find((run) => run.runId === runId)) return;
    controller.selectRun(runId);
  }

  const openRun: RunCtx["openRun"] = (runId, runSessionId, destination) => {
    void controller.refreshRun(runId, runSessionId)
      .then((view) => {
        if (!view) return;
        const planet = resolveScene(destination?.planet)?.id ?? "sun";
        if (planet === "sun" && isWorkItemSession(view.sessionId)) {
          navigate(workItemLink(workItemTaskId(view.sessionId), runId));
          return;
        }
        controller.selectRun(runId);
        setPlanetSessions((m) => ({ ...m, [planet]: view.sessionId }));
        selectWorkspaceRun(service.identity.tenantId, view.sessionId, planet, runId);
        setIsTaskTrayOpen(Boolean(destination?.showApprovals));
        const search = destination?.artifactId
          ? new URLSearchParams({ run: runId, artifact: destination.artifactId }).toString()
          : planet === "sun" ? "tab=chat" : "";
        navigate({ pathname: `/w/${planet}`, search });
      })
      .catch((error) => setServiceError(toServiceError(error)));
  };

  async function refreshActiveRun() {
    try {
      if (activeRun) await controller.refreshRun(activeRun.runId);
    } catch (error) {
      setServiceError(toServiceError(error));
    }
  }

  async function cancelActiveRun() {
    if (!canCancel || isCancelling) return;
    try {
      setServiceError(null);
      if (activeRun) await controller.cancelRun(activeRun.runId);
    } catch (error) {
      setServiceError(toServiceError(error));
    }
  }

  async function createRun(event?: FormEvent<HTMLFormElement>) {
    event?.preventDefault();
    const submitted = requestDraftState;
    const request = requestDraft.trim();
    if (!request || !targetSession) return;
    try {
      setServiceError(null);
      const runId = await submitToPlanet(ctx, target, request, submitted.files, { sessionId: targetSession });
      selectWorkspaceRun(service.identity.tenantId, targetSession, target, runId);
      clearDraftIfUnchanged(requestDraftKey, submitted);
      setModal(null);
      setIsChatOpen(false);
      if (target === "sun") navigate("/w/sun?tab=chat");
    } catch (error) {
      setServiceError(toServiceError(error));
    }
  }

  async function resumeActiveRun() {
    if (!canResume) return;
    try {
      setServiceError(null);
      if (activeRun) await controller.resumeRun(activeRun.runId);
    } catch (error) {
      setServiceError(toServiceError(error));
    }
  }

  function selectSession(id: string) {
    selectSessionFor("sun", id);
  }

  const ctx: RunCtx = {
    service,
    sessionId,
    selectSession,
    ensurePlanet,
    sessionForPlanet: (planet: string) => planetSessions[planet] ?? "",
    selectSessionFor,
    runtimeLabel,
    controller,
    runs,
    activeRun,
    workflow,
    requestDraft,
    setRequestDraft,
    createRun,
    selectRun,
    openRun,
    openNewTask: () => openModal("task"),
    reportError,
    refreshActiveRun: () => void refreshActiveRun(),
    cancelActiveRun: () => void cancelActiveRun(),
    resumeActiveRun: () => void resumeActiveRun(),
    canCancel,
    canResume,
    isCancelling,
    isResuming,
  };
  // The floating dock and approval tray follow the current workstation.
  const sceneCtx: RunCtx = scene && scene.id !== "sun" && planetSessions[scene.id]
    ? { ...ctx, sessionId: planetSessions[scene.id], selectSession: (id: string) => selectSessionFor(scene.id, id) }
    : ctx;

  return (
    <>
      <div className="app-shell" data-planet={scene?.id ?? "selector"} style={{ "--workspace-tint": scene?.accent } as CSSProperties} inert={!!modal}>
        <PlanetSwitcher scene={scene ?? null} mode={mini ? "mini" : service.mode} latency={latency} running={runningCount}
          onSettings={() => openModal("settings")} />
        <div className="studio-body">
          <header className="studio-header">
            <div className="studio-heading">
              <h1>{scene?.workspace ?? t("ps.starmap")}</h1>
              {mini && <span>{runtimeLabel}</span>}
              {scene && <span>{lang === "zh" ? scene.nameZh : scene.name}</span>}
            </div>
            <div className="studio-actions">
              <button className="launch-key" type="button" title={t("nav.launch") + " (⌘K)"} aria-label={t("nav.launch")}
                onClick={() => openModal("launcher")}><Icon name="search" size={15} /><kbd>⌘K</kbd></button>
              {scene && scene.id !== "sun" && scene.id !== "mars" && (
                <button className="dock-pill" onClick={() => { setChatInstant(false); setIsChatOpen(true); }}
                  aria-label={t("chat.dock")} title={`${t("chat.dock")} · @${scene.id} (⌘L)`} type="button"><Icon name="terminal" size={16} /></button>
              )}
              {activeRun && <button className="run-capsule" onClick={() => openRun(activeRun.runId, activeRun.sessionId)}
                title={`${t("app.open-run")} · ${activeRun.runId}`} type="button">
                <Icon name="activity" size={14} /><span>{statusLabel(activeRun.status)}</span>
              </button>}
              {targetSession && <TaskTray key={targetSession} ctx={sceneCtx} open={isTaskTrayOpen} onOpenChange={setIsTaskTrayOpen} />}
              <button className="btn primary new-task" onClick={() => openModal("task")}
                title={t("app.new-task-title")} type="button"><Icon name="plus" size={16} /><span>{t("app.new-task")}</span></button>
            </div>
          </header>

          {visibleServiceError && (
            <div className="service-error-banner" role="alert">
              <span className="service-error-icon"><Icon name="x" size={13} /></span>
              <div>
                <strong>{tk(`err.${visibleServiceError.code}`) ?? visibleServiceError.code}</strong>
                <span>{visibleServiceError.code}: {visibleServiceError.message}</span>
              </div>
              <button onClick={() => { setServiceError(null); controller.dismissError(); }} title={t("err.dismiss")} type="button">
                <Icon name="x" size={13} />
              </button>
            </div>
          )}

          <main className="route-host">
            <Routes>
              <Route index element={
                <MissionControl requestDraft={requestDraft} setRequestDraft={setRequestDraft} createRun={createRun} />
              } />
              <Route path="w/:sceneId" element={<WorkspaceHost ctx={ctx} />} />
            </Routes>
          </main>
        </div>
        {isChatOpen && targetSession && <GlobalChat key={target} planet={target} ctx={sceneCtx} instant={chatInstant} onClose={() => setIsChatOpen(false)} />}
      </div>

      {modal === "launcher" && <Launcher close={() => setModal(null)} open={setModal} />}
      {modal === "settings" && <GlobalSettings service={service} sessionId={sessionId} runs={ctx.runs} onClose={() => setModal(null)} />}
      {modal === "task" && (
        <div className="modal-backdrop" onMouseDown={() => setModal(null)}>
          <div className="create-modal" role="dialog" aria-modal="true" aria-labelledby="new-task-title" onMouseDown={(event) => event.stopPropagation()}>
            <header className="modal-heading">
              <div><h2 id="new-task-title">{t("app.new-task")}</h2></div>
              <button aria-label={t("settings.close")} className="modal-close" onClick={() => setModal(null)} type="button"><Icon name="x" size={16} /></button>
            </header>
            <form className="create-form" onSubmit={createRun}>
              <div className="field"><label htmlFor="new-task-request">{t("app.request")}</label>
                <textarea disabled={!targetSession} id="new-task-request" autoFocus onChange={(e) => setRequestDraft(e.target.value)} placeholder={t("app.request-placeholder")} rows={5} value={requestDraft} /></div>
              <div className="modal-footer">
                <span className="omni-meta">{runtimeLabel}</span>
                <button className="btn primary" disabled={!targetSession || !requestDraft.trim()} type="submit">{t("app.create-run")}</button>
              </div>
            </form>
          </div>
        </div>
      )}
    </>
  );
}

export default App;
