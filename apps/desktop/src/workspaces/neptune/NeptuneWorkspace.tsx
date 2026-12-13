import { useEffect, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { MEDIA_FILE as MEDIA } from "../../app/artifactLinks";
import { SCENES } from "../../app/scenes";
import { WorkspaceFrame } from "../../design-system/WorkspaceFrame";
import AgentComposer from "../../app/AgentComposer";
import { delegateToPlanet } from "../../app/delegate";
import { mediaDelegationRequest } from "./neptuneOps";
import NeptuneGenerate from "./NeptuneGenerate";
import { t, type I18nKey } from "../../app/i18n";
import type { RunCtx } from "../../app/runCtx";
import { WorkspaceTasks } from "../../app/WorkspaceTasks";
import { selectWorkspaceRun, workspaceRuns } from "../../app/workspaceSelection";
import type { AnimationWork, ArtifactPreview } from "../../types/service";
import { StatusBadge } from "../../app/ui";

/** Media Studio per hand-drawn spec §10 — type tabs | media canvas | ops.
 *  Previews come from the service's guarded, size-capped binary read
 *  (base64 over the transport) — real pixels/playback, not placeholders. */
const KINDS = { image: /\.(svg|png|jpe?g|gif|webp)$/i, video: /\.(mp4|webm)$/i, audio: /\.(wav|mp3)$/i, "3d": /\.glb$/i, all: /.*/ } as const;
const TABS: Record<keyof typeof KINDS, I18nKey> = { image: "nep.tab-image", video: "nep.tab-video", audio: "nep.tab-audio", "3d": "nep.tab-3d", all: "nep.tab-all" };

/** SVG goes through the redacted text read — its bytes can carry
 *  sensitive content that the raw binary path must never expose. */
function svgDataUrl(text: string): string {
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(text)}`;
}

function PreviewBody({ preview, name }: { preview: ArtifactPreview; name: string }) {
  if (preview.result !== "ok") {
    const key: I18nKey = preview.result === "missing" ? "art.missing"
      : preview.result === "too_large" ? "art.too-large"
      : preview.result === "unsupported" ? "art.unsupported"
      : "art.preview-failed";
    return <p className="omni-empty">{key === "art.preview-failed" ? t(key, { msg: preview.result }) : t(key)}</p>;
  }
  const src = `data:${preview.mime};base64,${preview.dataB64}`;
  if (preview.mime.startsWith("image/")) return <img alt={name} src={src} />;
  if (preview.mime.startsWith("video/")) return <video controls src={src} />;
  if (preview.mime.startsWith("audio/")) return <audio controls src={src} />;
  return <p className="omni-empty">{t("art.unsupported")}</p>;
}

export default function NeptuneWorkspace({ ctx }: { ctx: RunCtx }) {
  const [query] = useSearchParams();
  const run = query.get("run");
  const artifact = query.get("artifact");
  return <NeptuneStudio key={JSON.stringify([ctx.sessionId, run, artifact])} ctx={ctx}
    linked={run && artifact ? { runId: run, artifactId: artifact } : null} />;
}

type MediaSelection = { runId: string; artifactId: string };

function NeptuneStudio({ ctx, linked }: { ctx: RunCtx; linked: MediaSelection | null }) {
  const { runs, service } = ctx;
  const navigate = useNavigate();
  const scene = SCENES[8];
  const [mode, setMode] = useState<"generate" | "works">(linked ? "works" : "generate");
  const [tab, setTab] = useState<keyof typeof KINDS>("all");
  const [sel, setSel] = useState<MediaSelection | null>(linked);
  const [focusedRunId, setFocusedRunId] = useState<string | null>(null);
  const [op, setOp] = useState<{ ok: boolean; text: string } | null>(null);

  // 本台产物为默认范围 —— 其他工作台的媒体只有明确勾选才进入列表。
  const [allRuns, setAllRuns] = useState(false);
  const own = new Set(workspaceRuns(ctx, "neptune"));
  const scope = allRuns ? runs : runs.filter((r) => own.has(r) || (r.runId === linked?.runId && r.sessionId === ctx.sessionId));
  const visible = scope.flatMap((run) => run.artifacts
    .filter((a) => (allRuns || own.has(run) || a.artifactId === linked?.artifactId)
      && MEDIA.test(a.workspacePath || a.path) && KINDS[tab].test(a.workspacePath || a.path))
    .map((artifact) => ({ run, artifact })));
  const focusedRun = runs.find((run) => run.runId === focusedRunId);
  const cur = focusedRun
    ? visible.find((m) => m.run.runId === focusedRun.runId && m.artifact.artifactId === focusedRun.animation?.videoArtifactId)
    : sel ? visible.find((m) => m.run.runId === sel.runId && m.artifact.artifactId === sel.artifactId) : visible[0];
  const work = cur?.run.animation;
  const isSvg = /\.svg$/i.test(cur?.artifact.workspacePath || cur?.artifact.path || "");
  const [content, setContent] = useState<
    | { kind: "svg"; text: string; stale: boolean; result: string }
    | { kind: "bin"; preview: ArtifactPreview }
    | null
  >(null);
  const [readErr, setReadErr] = useState<string | null>(null);
  useEffect(() => {
    if (mode !== "works" || !cur) { setContent(null); return; }
    let staleFlag = false;
    setContent(null); setReadErr(null);
    const req = {
      sessionId: cur.run.sessionId,
      runId: cur.run.runId,
      artifactId: cur.artifact.artifactId,
    };
    const apply = (fn: () => void) => { if (!staleFlag) fn(); };
    const fail = (e: unknown) => apply(() => setReadErr(String(e instanceof Error ? e.message : e)));
    if (isSvg) {
      void service.readArtifact(req)
        .then((c) => apply(() => setContent({ kind: "svg", text: c.text, stale: c.stale, result: c.result })))
        .catch(fail);
    } else {
      void service.readArtifactPreview(req)
        .then((p) => apply(() => setContent({ kind: "bin", preview: p })))
        .catch(fail);
    }
    return () => { staleFlag = true; };
  }, [service, mode, cur?.artifact.artifactId, cur?.run.runId, cur?.run.sessionId, isSvg]);

  async function openSource(runId: string, work: AnimationWork) {
    const session = await service.createSession({ sessionId: `mars-source-${runId}`, planet: "mars" });
    const sessionId = session.sessionId;
    const workspaces = await service.listWorkspaces({ sessionId });
    const existing = workspaces.find((workspace) => workspace.path === work.workspaceRoot);
    const workspace = existing ?? await service.upsertWorkspace({
      sessionId,
      workspaceId: work.workspaceRoot,
      displayName: work.workspaceRoot.split("/").filter(Boolean).pop() ?? work.workspaceRoot,
      path: work.workspaceRoot,
    });
    await service.assignSessionWorkspace({ sessionId, workspaceId: workspace.workspaceId });
    ctx.selectSessionFor("mars", sessionId);
    navigate("/w/mars", { state: { source: { sessionId, root: work.workspaceRoot, path: work.sourcePath } } });
  }

  return (
    <WorkspaceFrame scene={scene}>
      <div className="nep-studio">
        <div className="seg-tabs nep-mode">
          <button className={mode === "generate" ? "on" : ""} aria-pressed={mode === "generate"} onClick={() => setMode("generate")} type="button">{t("nep.generate")}</button>
          <button className={mode === "works" ? "on" : ""} aria-pressed={mode === "works"} onClick={() => setMode("works")} type="button">{t("nep.works")}</button>
        </div>
        <div className="media">
          <div className="media-main">
            {mode === "generate" ? (
              <NeptuneGenerate ctx={ctx} onStarted={(runId) => {
                selectWorkspaceRun(service.identity.tenantId, ctx.sessionId, "neptune", runId);
                setFocusedRunId(runId);
                setTab("all");
                setMode("works");
              }} />
            ) : <>
              <div className="seg-tabs media-tabs">
                {(Object.keys(KINDS) as (keyof typeof KINDS)[]).map((k) => (
                  <button className={tab === k ? "on" : ""} key={k} onClick={() => { setTab(k); setSel(null); setFocusedRunId(null); }} type="button">{t(TABS[k])}</button>
                ))}
              </div>
              <div className="media-canvas">
                {cur ? (
                  <div className="media-svg">
                    {(content?.kind === "svg" ? content.stale : content?.preview.stale) && <p className="omni-empty">{t("art.stale")}</p>}
                    {readErr && <p className="omni-empty">{readErr}</p>}
                    {content?.kind === "svg" && (
                      content.result !== "ok"
                        ? <p className="omni-empty">{content.result === "missing" ? t("art.missing") : content.result === "unsupported" ? t("art.unsupported") : t("art.preview-failed", { msg: content.text })}</p>
                        : <img alt={cur.artifact.path.split("/").pop()} src={svgDataUrl(content.text)} />
                    )}
                    {content?.kind === "bin" && <PreviewBody name={cur.artifact.path.split("/").pop() ?? ""} preview={content.preview} />}
                    {!content && !readErr && <p className="omni-empty">…</p>}
                  </div>
                ) : focusedRun ? (
                  <div className="nep-work-empty">
                    <StatusBadge status={focusedRun.status} />
                    <p>{focusedRun.failure?.message ?? t("nep.no-video")}</p>
                    <button className="btn compact" onClick={() => ctx.openRun(focusedRun.runId, focusedRun.sessionId)} type="button">{t("nep.open-run")}</button>
                  </div>
                ) : <div className="empty-state"><p>{t("nep.no-artifacts", { type: t(TABS[tab]) })}</p></div>}
                {cur && (
                  <div className="ven-meta media-meta"><span>{cur.artifact.path}</span>
                    <button className="btn compact" onClick={() => ctx.openRun(cur.run.runId, cur.run.sessionId)} title={t("uranus.goto-run")} type="button">{cur.run.runId}</button>
                  </div>
                )}
              </div>
            </>}
            <AgentComposer ctx={ctx} planet="neptune" placeholder={t("nep.composer-ph")} />
          </div>
          <aside className="media-side">
            {mode === "works" && <>
              <h4 className="ws-mod">{t("nep.works")}
                <button className="btn compact" onClick={() => { setAllRuns((v) => !v); setFocusedRunId(null); }} title={t("nep.scope-hint")} type="button">
                  {allRuns ? t("nep.scope-all") : t("nep.scope-own")}
                </button>
              </h4>
              {visible.map(({ artifact: a, run }) => (
                <button className={`nep-thumb ${cur?.run.runId === run.runId && cur.artifact.artifactId === a.artifactId ? "on" : ""}`} key={`${run.runId}:${a.artifactId}`} onClick={() => { setFocusedRunId(null); setSel({ runId: run.runId, artifactId: a.artifactId }); setOp(null); }} type="button">
                  <span className="nep-thumb-kind">{a.path.split(".").pop()?.toUpperCase()}</span>
                  <span className="nep-thumb-title" title={a.path}>{run.animation?.styleName ?? a.path.split("/").pop()}</span>
                </button>
              ))}
              {cur && (
                <>
                  {work && (
                    <div className="nep-work-details">
                      <strong>{work.styleId} {work.styleName}</strong>
                      <span>{t("nep.seconds", { count: work.durationSeconds })} · {work.width} × {work.height}</span>
                      <button className="btn compact" onClick={() => ctx.openRun(cur.run.runId, cur.run.sessionId)} type="button">{t("nep.open-run")}</button>
                      {work.sourceArtifactId && <button className="btn secondary" onClick={() => void openSource(cur.run.runId, work).catch(ctx.reportError)} type="button">{t("nep.open-source")}</button>}
                    </div>
                  )}
                  <button className="btn secondary" onClick={() => {
                    setOp(null);
                    // 委派携带源产物引用 — 子任务拿到的是已验证的 artifact:
                    // ref（嵌在 handoff + 请求文本里），不是路径复述。
                    void delegateToPlanet(ctx, cur.run, "neptune", mediaDelegationRequest(cur.artifact.path, cur.run.runId), [`artifact:${cur.artifact.artifactId}`])
                      .then(() => setOp({ ok: true, text: t("nep.delegated") }))
                      .catch((e) => setOp({ ok: false, text: String(e instanceof Error ? e.message : e) }));
                  }} type="button">{t("nep.render-mp4")}</button>
                  {op && <p className="omni-empty" role={op.ok ? "status" : "alert"}>{op.text}</p>}
                </>
              )}
            </>}
            <WorkspaceTasks ctx={ctx} planet="neptune" />
          </aside>
        </div>
      </div>
    </WorkspaceFrame>
  );
}
