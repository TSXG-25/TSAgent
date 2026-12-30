import { LastUpdate } from "./LastUpdate";
import { isWorkItemSession } from "../../app/sessionWorkspace";
import { useEffect, useRef, useState } from "react";
import { Icon, MarkdownText, rel } from "../../app/ui";
import { t } from "../../app/i18n";
import { draftKey, useDraft, loadDraft, saveDraft } from "../../app/draftStore";
import { runAttachments } from "../../app/runAttachments";
import { useScrollFollow } from "../../app/useScrollFollow";
import type { RunCtx } from "../../app/runCtx";
import type { RunView } from "../../types";
import OmniLanding from "./OmniLanding";

function ChatActivity({ run, stopping, refresh }: { run: RunView; stopping: boolean; refresh: () => void }) {
  const toolLabels: Record<string, string> = {
    "browser.navigate": t("chat.openWeb"), "browser.snapshot": t("chat.readWeb"),
    browser_navigate: t("chat.openWeb"), browser_snapshot: t("chat.readWeb"),
    web_fetch: t("chat.readWeb"), web_search: t("chat.searchWeb"),
  };
  const steps = new Map<string, { label: string; result?: string }>();
  for (const { eventType, payload } of run.events) {
    if (!payload) continue;
    const id = String(payload.task_id);
    if (eventType === "task_started") {
      const target = String(payload.target || "").split(/[?#]/)[0];
      const tool = String(payload.tool || payload.verb || "");
      steps.set(id, { label: [toolLabels[tool] || tool, target].filter(Boolean).join(" · ") });
    } else if (eventType === "task_completed") {
      const step = steps.get(id);
      if (step) step.result = payload.status === "succeeded" ? t("chat.done") : t("chat.failed");
    }
  }
  const history = [...steps.values()];
  const current = history.filter(step => !step.result).at(-1);
  const last = history.at(-1);
  const status = run.status === "cancelled" ? t("chat.stopped")
    : stopping || run.status === "cancelling" ? t("chat.stopping")
    : run.progressUnavailable ? t("chat.read")
    : run.status === "blocked" ? run.failure?.message || t("wi.block")
    : run.status === "pending" ? t("wi.waiting")
    : run.status === "active" ? current ? t("chat.working") + " · " + current.label
      : last?.result ? last.label + " · " + last.result : t("chat.wait")
    : !run.output && !run.failure && ["timed_out", "failed"].includes(run.status) ? t("chat.failed") : "";
  return <>{status && <div className="omni-feedback" role="status">{status}
    {run.progressUnavailable && <button className="btn compact" onClick={refresh}>{t("chat.refresh")}</button>}
  </div>}
  {["pending", "active", "cancelling"].includes(run.status) && <LastUpdate run={run} />}
  {history.length > 0 && <details className="omni-feedback"><summary>{t("chat.progress")} · {history.length}</summary>
    {history.map((step, i) => <div key={i}>{step.label} · {step.result || "—"}</div>)}
  </details>}</>;
}

export default function RunThread({ ctx, viewRun }: { ctx: RunCtx; viewRun?: RunView }) {
  const { service, sessionId, runs } = ctx;
  const key = draftKey(service.identity.tenantId, sessionId, "chat");
  const [draft, setDraft] = useDraft(key);
  const [edit, setEdit] = useState<{ id: string; text: string }>();
  const [pending, setPending] = useState<{ id: string; text: string }>();
  const sending = !!pending;
  const [stopping, setStopping] = useState("");
  const [error, setError] = useState("");
  const [unsent, setUnsent] = useState("");
  const active = runs.find(r => r.sessionId === sessionId && ["active", "pending", "cancelling"].includes(r.status));
  const mounted = useRef(false);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);

  async function send(revision = false) {
    const text = (revision ? edit!.text : draft.text).trim();
    if (!text || sending || active) return;
    const requestId = crypto.randomUUID();
    setPending({ id: requestId, text }); setError(""); setUnsent("");
    if (!revision) setDraft({ text: "", files: [] });
    try {
      const target = revision ? (await service.createSession({
        sessionId: "session-sun-" + crypto.randomUUID(), planet: "sun", forkBeforeRunId: edit!.id,
      })).sessionId : sessionId;
      await ctx.controller.startRun({ requestId, sessionId: target, requestText: text, originPlanet: "sun", metadata: { chat_only: true } });
      if (revision) {
        if (mounted.current) ctx.selectSession(target);
      }
    } catch (e) {
      if (!revision) {
        const current = loadDraft(key);
        if (current.text) setUnsent(draft.text);
        else saveDraft(key, draft);
      }
      setError(e instanceof Error ? e.message : String(e));
    } finally { setPending(undefined); }
  }
  const previewSeq = useRef(0);
  const [artPreview, setArtPreview] = useState<{ id: string; text: string; stale: boolean; result: string } | null>(null);
  const isBlocked = viewRun?.status === "blocked";
  // thread scroll-follow keyed by the viewed run — restores its position
  const thread = useScrollFollow(viewRun?.runId ?? "landing");
  useEffect(() => { if (viewRun) thread.onContentGrow(); });

  return <>
    <div className="omni-thread3" onScroll={thread.onScroll} ref={thread.ref}>
      {!viewRun && !pending && !draft.text && <OmniLanding onExample={text => setDraft({ ...draft, text })} />}
      {runs.filter((r) => r.sessionId === sessionId && !isWorkItemSession(r.sessionId))
        .sort((a, b) => (a.createdAt ?? "").localeCompare(b.createdAt ?? ""))
        .map((r) => {
        const conv = r.conversation ?? [];
        const isStream = (m: (typeof conv)[number]) => (m as { streaming?: boolean }).streaming === true;
        const liveReply = conv.filter(isStream).slice(-1)[0];
        const showLive = liveReply !== undefined && !(r.output && r.output.text);
        return (
        <div className="sess-run" data-run={r.runId} key={r.runId}>
          {r.request && (
            <article className="msg3 user">
              <div className="msg3-head"><span>{t("chat.you")}</span><time>{rel(r.createdAt)}</time>
                <button type="button" className="btn compact" disabled={sending || !!active}
                  onClick={() => setEdit({ id: r.runId, text: r.request })}>{t("sun.retry-edit")}</button>
              </div>
              {edit?.id === r.runId ? <form className="chat-edit" onSubmit={e => { e.preventDefault(); void send(true); }}>
                <textarea rows={3} autoFocus aria-label={t("sun.retry-edit")} value={edit.text}
                  onChange={e => setEdit({ ...edit, text: e.target.value })} />
                <small>{t("sun.retry-note")}</small>
                <div className="wi-actions">
                  <button type="button" className="btn compact" onClick={() => setEdit(undefined)}>{t("common.cancel")}</button>
                  <button className="btn primary" disabled={!edit.text.trim() || sending || !!active}>{t("sun.retry-send")}</button>
                </div>
              </form> : <div className="msg3-body"><MarkdownText text={r.request} /></div>}
              {runAttachments(r.runId).length > 0 && (
                <div className="attach-row">
                  {runAttachments(r.runId).map((f, i) => (
                    <span className="attach-chip" key={i} title={f}>📎 {f.split("/").pop()}</span>
                  ))}
                </div>
              )}
            </article>
          )}
          {(!showLive || stopping === r.runId || r.progressUnavailable) && <ChatActivity run={r} stopping={stopping === r.runId}
            refresh={() => void ctx.controller.refreshRun(r.runId, sessionId).catch(ctx.reportError)} />}
          {r.artifactsUnavailable && <small>{t("wi.artifactError")}</small>}
          {showLive && (
            <article className="msg3 assistant">
              <div className="msg3-head"><span>霄</span><time></time></div>
              <div className="msg3-body"><MarkdownText text={liveReply.content} /><span className="msg-caret" /></div>
              <button className="msg-copy" onClick={() => void navigator.clipboard.writeText(liveReply.content)} title={t("common.copy")}>{t("common.copy")}</button>
            </article>
          )}
          {r.output && (
            <article className="msg3 assistant durable-output">
              <div className="msg3-head"><span>霄</span><time>{rel(r.output.createdAt)}</time></div>
              <div className="msg3-body"><MarkdownText text={r.output.text} /></div>
            </article>
          )}
        </div>
        );
      })}
      {pending && !runs.some(r => r.requestId === pending.id) && <article className="msg3 user">
        <div className="msg3-body">{pending.text}</div>
        <small role="status">{t("chat.sending")}</small>
      </article>}
      {/* TASK OUTPUTS — shown for completed/failed/cancelled alike;
          preview rides the existing readArtifact contract; references
          stay opaque (artifactId copied, paths never concatenated) */}
      {viewRun && viewRun.artifacts.length > 0 && (
        <article className="msg3 artifacts">
          <div className="msg3-head"><span className="mod-title">{t("sun.task-outputs")}</span><em></em></div>
          <div className="artifact-rows">
            {viewRun.artifacts.map((a) => (
              <div className="artifact-item" key={a.artifactId}>
                <div className={`artifact-row ${a.status}`} title={a.path}>
                  <Icon name="file" size={15} />
                  <strong>{a.path.split("/").pop() ?? a.artifactId}</strong>
                  <em className={a.status === "generated" ? "" : "pending"}>{a.status}</em>
                  <span className="artifact-acts">
                    <button className="btn compact" aria-label={t("artifact.preview")} title={t("artifact.preview")} aria-expanded={artPreview?.id === a.artifactId} onClick={() => {
                      const seq = ++previewSeq.current;
                      setArtPreview(null);
                      if (artPreview?.id === a.artifactId) return;
                      void service.readArtifact({
                        sessionId: viewRun.sessionId,
                        runId: viewRun.runId, artifactId: a.artifactId,
                      }).then((content) => {
                        if (previewSeq.current === seq) setArtPreview({ id: a.artifactId, ...content });
                      }, (error) => {
                        if (previewSeq.current === seq) setArtPreview({
                          id: a.artifactId, text: String(error instanceof Error ? error.message : error), stale: false, result: "error",
                        });
                      });
                    }} type="button"><Icon name="eye" size={15} /></button>
                    <button className="btn compact" aria-label={t("artifact.copy-ref")} title={t("artifact.copy-ref")} onClick={() => void navigator.clipboard.writeText(a.artifactId)} type="button"><Icon name="copy" size={15} /></button>
                    {a.path && <button className="btn compact" aria-label={t("artifact.reveal")} title={t("artifact.reveal")} onClick={() => void service.revealPath(a.path)} type="button"><Icon name="folder" size={15} /></button>}
                  </span>
                </div>
                {artPreview?.id === a.artifactId && (
                  <div className="artifact-preview">
                    {artPreview.result !== "ok" && <p className="omni-empty">{artPreview.result}: {artPreview.text.slice(0, 200)}</p>}
                    {artPreview.stale && <p className="omni-empty">file changed since recorded</p>}
                    <pre className="artifact-preview-body">{artPreview.text.slice(0, 4000)}</pre>
                  </div>
                )}
              </div>
            ))}
          </div>
        </article>
      )}
      {viewRun?.failure && !isBlocked && <article className="msg3 error"><div className="msg3-body">{viewRun.failure.message}</div></article>}
      {thread.hasNew && (
        <button className="scroll-pill" onClick={thread.toBottom} type="button">{t("thread.new-content")} ↓</button>
      )}
    </div>
    <form className="chat-compose" onSubmit={e => { e.preventDefault(); void send(); }}>
      {error && <p role="alert">{error}</p>}
      {unsent && <details><summary>{t("chat.unsent")}</summary>{unsent}</details>}
      <textarea aria-label={t("sun.chat-hint")} placeholder={t("sun.chat-hint")} rows={2} value={draft.text}
        onChange={e => setDraft({ ...draft, text: e.target.value })}
        onKeyDown={e => {
          if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); void send(); }
        }} />
      {active ? <button type="button" className="btn secondary" disabled={!!stopping || active.status === "cancelling"}
        onClick={() => {
          setStopping(active.runId);
          void ctx.controller.cancelRun(active.runId).catch(ctx.reportError).finally(() => setStopping(""));
        }}>{t("composer.stop")}</button>
        : <button className="btn primary" aria-label={t("composer.send-enter")} disabled={sending || !draft.text.trim() || !sessionId}>
          <Icon name="send" size={16} /></button>}
    </form>
  </>;
}
