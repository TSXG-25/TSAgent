import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { DOCUMENT_FILE as DOC_RE } from "../../app/artifactLinks";
import { SCENES } from "../../app/scenes";
import { WorkspaceFrame } from "../../design-system/WorkspaceFrame";
import AgentComposer from "../../app/AgentComposer";
import { submitToPlanet } from "../../app/delegate";
import { MarkdownText } from "../../app/ui";
import { t } from "../../app/i18n";
import type { RunCtx } from "../../app/runCtx";
import type { ArtifactView, RunView } from "../../types";
import { AgentServiceClientError, type WorkspaceFileContent } from "../../types/service";
import { selectWorkspaceRun, useWorkspaceCurrentRun, workspaceRuns } from "../../app/workspaceSelection";
import { WorkspaceTasks } from "../../app/WorkspaceTasks";
import { diffLines, type DiffLine } from "./venusDiff";

type DocEntry = {
  key: string;
  path: string;
  name: string;
  workspaceRoot?: string;
  run?: RunView;
  artifact?: ArtifactView;
};

type DocContent = { text: string; result: string; stale?: boolean };
type Draft = {
  file: WorkspaceFileContent;
  text: string;
  saving: boolean;
  conflict: boolean;
  error: string;
};
type Revision = { runId: string; base: WorkspaceFileContent };
type DiffState = { basePath: string; newPath: string; lines: DiffLine[] };

const STYLE_PATH = "style.md";

function newDraft(file: WorkspaceFileContent, text = file.text): Draft {
  return { file, text, saving: false, conflict: false, error: "" };
}

function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

function saveError(draft: Draft, error: unknown): Draft {
  const conflict = error instanceof AgentServiceClientError && error.code === "STALE_DOCUMENT";
  return { ...draft, saving: false, conflict, error: conflict ? "" : errorText(error) };
}

function fileKey(root: string, path: string): string {
  return JSON.stringify([root, path]);
}

function DocumentPane({ ctx, doc, filesRevision, onSaved }: {
  ctx: RunCtx;
  doc: DocEntry;
  filesRevision: number;
  onSaved: (file: WorkspaceFileContent) => void;
}) {
  const { service, sessionId } = ctx;
  const { path, workspaceRoot } = doc;
  const artifactId = doc.artifact?.artifactId;
  const runId = doc.run?.runId;
  const runSessionId = doc.run?.sessionId;
  const writing = doc.run?.writing;
  const inProject = Boolean(path && workspaceRoot && workspaceRoot === ctx.workspacePath);

  const [content, setContent] = useState<DocContent | null>(null);
  const [edit, setEdit] = useState<Draft | null>(null);
  const [readingEdit, setReadingEdit] = useState(false);
  const [editError, setEditError] = useState("");
  const [reviseInput, setReviseInput] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [revision, setRevision] = useState<Revision | null>(null);
  const [diff, setDiff] = useState<DiffState | null>(null);
  const [reviseError, setReviseError] = useState("");

  useEffect(() => {
    let current = true;
    const read = artifactId && runId && runSessionId
      ? service.readArtifact({ sessionId: runSessionId, runId, artifactId })
      : service.readWorkspaceFile({ sessionId, path }).then((file) => ({ text: file.text, result: "ok" }));
    void read.then(
      (preview) => { if (current) setContent(preview); },
      (error) => { if (current) setContent({ text: errorText(error), result: "error" }); },
    );
    return () => { current = false; };
  }, [service, sessionId, path, artifactId, runId, runSessionId, filesRevision]);

  async function readCurrentDocument() {
    const file = await service.readWorkspaceFile({ sessionId, path });
    if (file.workspaceRoot !== workspaceRoot) throw new Error(t("ven.workspace-changed"));
    return file;
  }

  async function startEdit() {
    setReadingEdit(true);
    setEditError("");
    try {
      setEdit(newDraft(await readCurrentDocument()));
    } catch (error) {
      setEditError(errorText(error));
    } finally {
      setReadingEdit(false);
    }
  }

  async function saveEdit() {
    if (!edit) return;
    const { file, text } = edit;
    setEdit({ ...edit, saving: true, error: "" });
    try {
      const saved = await service.writeWorkspaceFile({
        sessionId, path: file.path, workspaceRoot: file.workspaceRoot, content: text, baseDigest: file.digest,
      });
      setContent({ text, result: "ok", stale: Boolean(artifactId && saved.digest !== doc.artifact?.digest) });
      onSaved({ ...saved, text });
      setEdit((current) => current && current.text !== text
        ? newDraft({ ...saved, text }, current.text)
        : null);
    } catch (error) {
      setEdit((current) => current && saveError(current, error));
    }
  }

  async function submitRevision() {
    const instruction = reviseInput?.trim();
    if (!instruction) return;
    setSubmitting(true);
    setReviseError("");
    setDiff(null);
    try {
      const base = await readCurrentDocument();
      const id = await submitToPlanet(ctx, "venus", instruction, [], {
        writing: { basePath: base.path, baseDigest: base.digest, workspaceRoot: base.workspaceRoot },
      });
      selectWorkspaceRun(service.identity.tenantId, sessionId, "venus", id);
      setRevision({ runId: id, base });
      setReviseInput(null);
    } catch (error) {
      setReviseError(errorText(error));
    } finally {
      setSubmitting(false);
    }
  }

  const revisionRun = revision && ctx.runs.find((run) => run.runId === revision.runId && run.sessionId === sessionId);
  const revisionStatus = revisionRun ? revisionRun.status : undefined;
  const revisionFailure = revisionRun ? revisionRun.failure?.message : undefined;
  const outputPath = revisionRun ? revisionRun.writing?.outputPath : undefined;
  const outputArtifactId = revisionRun && outputPath
    ? revisionRun.artifacts.find((artifact) => artifact.workspacePath === outputPath && artifact.status === "verified")?.artifactId
    : undefined;

  useEffect(() => {
    if (!revision) return;
    if (revisionStatus === "failed" || revisionStatus === "cancelled" || revisionStatus === "timed_out") {
      setReviseError(revisionFailure || t("ven.revise-failed", { runId: revision.runId }));
      setRevision(null);
      return;
    }
    if (revisionStatus !== "completed") return;
    if (!outputArtifactId || !outputPath) {
      setReviseError(t("ven.revise-failed", { runId: revision.runId }));
      setRevision(null);
      return;
    }
    let current = true;
    void service.readArtifact({ sessionId, runId: revision.runId, artifactId: outputArtifactId }).then(
      (result) => {
        if (!current) return;
        if (result.result === "ok" && !result.stale) {
          setDiff({ basePath: revision.base.path, newPath: outputPath, lines: diffLines(revision.base.text, result.text) });
        } else {
          setReviseError(t("ven.revise-artifact-unavailable", { path: outputPath }));
        }
        setRevision(null);
      },
      (error) => {
        if (!current) return;
        setReviseError(errorText(error));
        setRevision(null);
      },
    );
    return () => { current = false; };
  }, [revision, revisionStatus, revisionFailure, outputArtifactId, outputPath, service, sessionId]);

  return (
    <>
      <header className="muse-title">
        <strong>{doc.name}</strong>
        <code>{path || doc.artifact?.reference}</code>
        {runId && <code>{runId}</code>}
        {writing?.styleSource && (
          <span className="ven-style-used" title={writing.styleText}>
            {t(writing.styleSource === "project" ? "ven.used-project" : "ven.used-personal")}
          </span>
        )}
        {!edit && inProject && (
          <>
            <button className="ven-link" type="button" disabled={readingEdit} onClick={startEdit}>{t("ven.edit")}</button>
            <button className="ven-link" type="button" disabled={submitting || Boolean(revision)} onClick={() => setReviseInput("")}>
              {t("ven.edit-this")}
            </button>
          </>
        )}
      </header>
      {reviseInput !== null && (
        <div className="ven-revise">
          <input
            aria-label={t("ven.revise-ph")} placeholder={t("ven.revise-ph")}
            disabled={submitting} value={reviseInput} onChange={(event) => setReviseInput(event.target.value)}
          />
          <button className="btn" type="button" disabled={submitting || !reviseInput.trim()} onClick={submitRevision}>{t("ven.revise-go")}</button>
          <button className="btn" type="button" disabled={submitting} onClick={() => setReviseInput(null)}>{t("ven.cancel")}</button>
        </div>
      )}
      {editError && <p className="ven-conflict">{editError}</p>}
      {reviseError && <p className="ven-conflict">{reviseError}</p>}
      {revision && (
        <p className="omni-empty">
          {t(revisionStatus === "blocked" ? "ven.revise-blocked" : "ven.revising", { runId: revision.runId })}
        </p>
      )}
      <div className="muse-body">
        {edit ? (
          <>
            {edit.error && <p className="ven-conflict">{edit.error}</p>}
            {edit.conflict && (
              <p className="ven-conflict">
                {t("ven.conflict")}
                <button className="ven-link" type="button" disabled={readingEdit} onClick={startEdit}>{t("ven.reload")}</button>
              </p>
            )}
            {edit.file.redacted && <p className="ven-conflict">{t("ven.read-only")}</p>}
            <textarea aria-label={t("ven.edit")} className="ven-editor" value={edit.text} readOnly={edit.file.redacted}
              onChange={(event) => setEdit({ ...edit, text: event.target.value })} rows={16} />
            <div className="ven-editbar">
              {!edit.file.redacted && (
                <button className="btn" type="button" disabled={edit.saving || readingEdit || edit.conflict} onClick={saveEdit}>{t("ven.save")}</button>
              )}
              <button className="btn" type="button" disabled={edit.saving || readingEdit} onClick={() => setEdit(null)}>{t("ven.cancel")}</button>
            </div>
          </>
        ) : diff ? (
          <div className="ven-diff">
            <p className="ven-diff-head">{t("ven.diff-head", { old: diff.basePath, next: diff.newPath })}</p>
            {diff.lines.map((line, index) => (
              <div key={index} className={`ven-diff-line ${line.kind}`}>
                <span className="ven-diff-sign">{line.kind === "add" ? "+" : line.kind === "del" ? "−" : " "}</span>
                {line.text}
              </div>
            ))}
            <button className="ven-link" type="button" onClick={() => setDiff(null)}>{t("ven.diff-close")}</button>
          </div>
        ) : (
          <>
            {content?.stale && <p className="omni-empty">{t("art.stale")}</p>}
            {content && content.result !== "ok" && (
              <p className="omni-empty">
                {content.result === "missing" ? t("art.missing") : content.result === "unsupported" ? t("art.unsupported") : t("art.preview-failed", { msg: content.text })}
              </p>
            )}
            {content?.result === "ok"
              ? (/\.md$/i.test(doc.name)
                ? <div className="muse-md"><MarkdownText text={content.text} /></div>
                : <pre>{content.text}</pre>)
              : !content && <pre>…</pre>}
          </>
        )}
      </div>
    </>
  );
}

export default function VenusWorkspace({ ctx }: { ctx: RunCtx }) {
  const [query] = useSearchParams();
  const run = query.get("run");
  const artifact = query.get("artifact");
  return (
    <WorkspaceFrame scene={SCENES[2]} ctx={ctx}>
      <VenusSession key={JSON.stringify([ctx.service.identity.tenantId, ctx.sessionId, ctx.workspacePath, run, artifact])}
        ctx={ctx} linkedRun={run} linkedArtifact={artifact} />
    </WorkspaceFrame>
  );
}

function VenusSession({ ctx, linkedRun, linkedArtifact }: { ctx: RunCtx; linkedRun: string | null; linkedArtifact: string | null }) {
  const { service, sessionId, workspacePath } = ctx;
  const currentRun = useWorkspaceCurrentRun(ctx, "venus");
  const [sel, setSel] = useState<string | null>(null);
  const [wsFiles, setWsFiles] = useState<string[]>([]);
  const [filesRevision, setFilesRevision] = useState(0);
  const [filesError, setFilesError] = useState("");
  const [personal, setPersonal] = useState({ text: "", draft: "", saving: false, error: "" });
  const [project, setProject] = useState<Draft | "missing" | null>(null);
  const [projectError, setProjectError] = useState("");
  const [styleRevision, setStyleRevision] = useState(0);

  useEffect(() => {
    if (!workspacePath) return;
    let current = true;
    void service.listWorkspaceFiles({ sessionId }).then((files) => {
      if (!current) return;
      setWsFiles(files.map((file) => file.path).filter((path) => DOC_RE.test(path)));
      setFilesError("");
    }, (error) => { if (current) setFilesError(errorText(error)); });
    return () => { current = false; };
  }, [service, sessionId, workspacePath, filesRevision]);

  useEffect(() => {
    let current = true;
    void service.getVenusStyle({ sessionId }).then(
      (style) => { if (current) setPersonal({ text: style.text, draft: style.text, saving: false, error: "" }); },
      (error) => { if (current) setPersonal((draft) => ({ ...draft, error: errorText(error) })); },
    );
    return () => { current = false; };
  }, [service, sessionId]);

  useEffect(() => {
    if (!workspacePath) return;
    let current = true;
    void service.readWorkspaceFile({ sessionId, path: STYLE_PATH }).then((file) => {
      if (!current) return;
      if (file.workspaceRoot !== workspacePath) {
        setProjectError(t("ven.workspace-changed"));
        return;
      }
      setProject(newDraft(file));
      setProjectError("");
    }, (error) => {
      if (!current) return;
      if (error instanceof AgentServiceClientError && error.code === "DOCUMENT_NOT_FOUND") {
        setProject("missing");
        setProjectError("");
      } else {
        setProjectError(errorText(error));
      }
    });
    return () => { current = false; };
  }, [service, sessionId, workspacePath, styleRevision]);

  const docs = useMemo(() => {
    const entries = new Map<string, DocEntry>();
    const target = ctx.runs.find((r) => r.runId === linkedRun && r.sessionId === sessionId);
    const linked = target?.artifacts.find((a) => a.artifactId === linkedArtifact);
    if (target && linked) {
      const key = `${target.runId}:${linked.artifactId}`;
      entries.set(key, { key, run: target, artifact: linked, path: linked.workspacePath ?? "",
        name: linked.workspacePath || linked.path, workspaceRoot: target.writing?.workspaceRoot });
    }
    for (const run of workspaceRuns(ctx, "venus")) {
      for (const artifact of run.artifacts) {
        if (run.runId === linkedRun && artifact.artifactId === linkedArtifact) continue;
        const path = artifact.workspacePath ?? "";
        const name = path || artifact.path;
        if (!DOC_RE.test(name)) continue;
        const workspaceRoot = run.writing?.workspaceRoot;
        const key = path && workspaceRoot ? fileKey(workspaceRoot, path) : `${run.runId}:${artifact.artifactId}`;
        if (!entries.has(key)) entries.set(key, { key, path, name, workspaceRoot, run, artifact });
      }
    }
    if (workspacePath) {
      for (const path of wsFiles) {
        const key = fileKey(workspacePath, path);
        if (!entries.has(key)) entries.set(key, { key, path, name: path, workspaceRoot: workspacePath });
      }
    }
    return [...entries.values()];
  }, [ctx.runs, sessionId, workspacePath, wsFiles, linkedRun, linkedArtifact]);
  const cur = docs.find((doc) => doc.key === sel)
    ?? (linkedArtifact ? docs.find((doc) => doc.run?.runId === linkedRun && doc.artifact?.artifactId === linkedArtifact) : docs[0]);
  // Keep the open base selected when a newer revision enters the list.
  if (cur && cur.key !== sel) setSel(cur.key);
  const projectDraft = project && project !== "missing" ? project : null;
  const styleSource = projectDraft?.file.text.trim() ? "project" : personal.text.trim() ? "personal" : "";

  async function savePersonal() {
    const text = personal.draft;
    setPersonal({ ...personal, saving: true, error: "" });
    try {
      const saved = await service.saveVenusStyle({ sessionId, text });
      setPersonal((current) => ({ text: saved.text, draft: current.draft === text ? saved.text : current.draft, saving: false, error: "" }));
    } catch (error) {
      setPersonal((current) => ({ ...current, saving: false, error: errorText(error) }));
    }
  }

  async function saveProject() {
    if (!projectDraft) return;
    const { file, text } = projectDraft;
    setProject({ ...projectDraft, saving: true, error: "" });
    try {
      const saved = await service.writeWorkspaceFile({
        sessionId, path: file.path, workspaceRoot: file.workspaceRoot, content: text,
        baseDigest: file.digest, createOnly: file.digest === "",
      });
      setProject((current) => current && current !== "missing" ? newDraft({ ...saved, text }, current.text) : current);
      setFilesRevision((revision) => revision + 1);
    } catch (error) {
      setProject((current) => current && current !== "missing" ? saveError(current, error) : current);
    }
  }

  function updateProjectStyle(file: WorkspaceFileContent) {
    if (file.path !== STYLE_PATH) return;
    setProject((current) => current && current !== "missing" && current.text !== current.file.text
      ? { ...current, conflict: true }
      : newDraft(file));
  }

  return (
    <div className="muse">
      <aside className="muse-left">
        <section className="muse-block">
          <h4 className="ws-mod">{t("ven.files")}</h4>
          {docs.map((doc) => (
            <button
              className={`muse-file ${cur?.key === doc.key ? "on" : ""}`}
              key={doc.key} type="button" onClick={() => setSel(doc.key)}
            >
              📄 {doc.name}
              <small className="ven-src">{doc.artifact ? t("ven.src-agent") : t("ven.src-file")}</small>
            </button>
          ))}
          {filesError ? <p className="ven-conflict">{filesError}</p> : docs.length === 0 && <p className="omni-empty">{t("ven.no-files")}</p>}
        </section>
        <section className="muse-block muse-style">
          <h4 className="ws-mod">{t("ven.stylistic")}
            <span className="ven-effective">{styleSource === "project" ? t("ven.style-project") : styleSource === "personal" ? t("ven.style-personal") : t("ven.style-none")}</span>
          </h4>
          <label className="ven-style-label">{t("ven.project-style")}</label>
          {projectError && <p className="ven-conflict">{projectError}</p>}
          {projectDraft && (
            <>
              <textarea aria-label={t("ven.project-style")} value={projectDraft.text} readOnly={projectDraft.file.redacted}
                onChange={(event) => setProject({ ...projectDraft, text: event.target.value })} rows={4} />
              {projectDraft.error && <p className="ven-conflict">{projectDraft.error}</p>}
              {projectDraft.conflict && (
                <p className="ven-conflict">
                  {t("ven.style-conflict")}
                  <button className="ven-link" type="button" onClick={() => setStyleRevision((revision) => revision + 1)}>{t("ven.reload")}</button>
                </p>
              )}
              {projectDraft.file.redacted
                ? <p className="ven-conflict">{t("ven.read-only")}</p>
                : <button className="ven-link" type="button"
                    disabled={projectDraft.saving || projectDraft.conflict || projectDraft.text === projectDraft.file.text}
                    onClick={saveProject}>{t("ven.save-style")}</button>}
            </>
          )}
          {project === "missing" && workspacePath && (
            <button className="ven-link" type="button" onClick={() => setProject(newDraft({
              path: STYLE_PATH, workspaceRoot: workspacePath, text: "", digest: "", redacted: false,
            }, "# style.md\n\n- "))}>{t("ven.create-style")}</button>
          )}
          <label className="ven-style-label">{t("ven.personal-style")}</label>
          <textarea aria-label={t("ven.personal-style")} value={personal.draft} onChange={(event) => setPersonal({ ...personal, draft: event.target.value })} rows={4} />
          {personal.error && <p className="ven-conflict">{personal.error}</p>}
          <button className="ven-link" type="button" disabled={personal.saving || personal.draft === personal.text} onClick={savePersonal}>{t("ven.save-style")}</button>
        </section>
      </aside>

      <main className="muse-main">
        {currentRun && (
          <div className="ws-hud"><span className="hud-mark">◈</span>
            <div className="ws-hud-info"><strong>{cur?.name ?? "Muse"}</strong>
              <small><code>{currentRun.runId}</code> · {currentRun.status}</small></div>
          </div>
        )}
        {cur
          ? <DocumentPane key={cur.key} ctx={ctx} doc={cur} filesRevision={filesRevision} onSaved={updateProjectStyle} />
          : <div className="empty-state"><p>{t("ven.select-work")}</p></div>}
        <AgentComposer ctx={ctx} planet="venus" placeholder={t("ven.composer-ph")} />
      </main>

      <aside className="muse-right">
        <div className="muse-reco">
          <h4 className="ws-mod">{t("ven.effective")}</h4>
          <p>{t(styleSource === "project" ? "ven.eff-project" : styleSource === "personal" ? "ven.eff-personal" : "ven.eff-none")}</p>
        </div>
        <WorkspaceTasks ctx={ctx} planet="venus" />
        <div className="ws-statusbar"><span>{docs.length} FILES</span><span>{styleSource ? `STYLE: ${styleSource.toUpperCase()}` : "NO STYLE"}</span><span className="right">venus</span></div>
      </aside>
    </div>
  );
}
