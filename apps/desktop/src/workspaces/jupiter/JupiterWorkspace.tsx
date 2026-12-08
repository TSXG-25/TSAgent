import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { SCENES } from "../../app/scenes";
import { WorkspaceFrame } from "../../design-system/WorkspaceFrame";
import { t } from "../../app/i18n";
import { takeOpenTarget, setOpenTarget } from "../../app/openTarget";
import { accessRows, createPreviewGate } from "./jupiterAccess";
import { EMPTY_FILTER, factId, factProvenance, filterFacts, filterOptions, memoryMap } from "./jupiterMemory";
import type { FactFilter, MapNode } from "./jupiterMemory";
import type { RunCtx } from "../../app/runCtx";
import { WorkspaceTasks } from "../../app/WorkspaceTasks";
import type { FactRecordSummary, HistoryEntry, JupiterArtifactSummary, MotifSummary } from "../../types/service";

type Selection =
  | { kind: "fact"; id: string }
  | { kind: "artifact"; id: string }
  | null;

/** Archive — memory list/search + star map (provenance from recorded
 *  references), artifact retrieval, session history. The map draws edges
 *  only where a recorded reference resolves to a real record. */
export default function JupiterWorkspace({ ctx }: { ctx: RunCtx }) {
  const { service } = ctx;
  const navigate = useNavigate();
    const scene = SCENES[5];
  const [tab, setTab] = useState<"memory" | "file" | "history">("memory");
  const [view, setView] = useState<"list" | "map">("list");
  const [facts, setFacts] = useState<FactRecordSummary[]>([]);
  const [motifs, setMotifs] = useState<MotifSummary[]>([]);
  const [files, setFiles] = useState<JupiterArtifactSummary[]>([]);
  const [sel, setSel] = useState<Selection>(null);
  const [history, setHistory] = useState<HistoryEntry[]>([]);
  const [filter, setFilter] = useState<FactFilter>(EMPTY_FILTER);
  const [err, setErr] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [preview, setPreview] = useState<string | null>(null);
  // Another workstation may ask us to open a specific record — consumed once
  // via the lazy initializer (a useRef arg would re-run takeOpenTarget on
  // every render and could swallow a target mid-render).
  const [pendingTarget] = useState(takeOpenTarget);
  const targetApplied = useRef(false);

  const req = useCallback(() => ({ sessionId: ctx.sessionId }), [service, ctx.sessionId]);
  const previewGate = useMemo(() => createPreviewGate(), []);
  useEffect(() => { previewGate.invalidate(); setPreview(null); }, [previewGate, sel]);
  useEffect(() => {
    service.listFacts(req()).then(setFacts).catch((e) => { setFacts([]); setErr(String(e)); });
    service.listMotifs(req()).then(setMotifs).catch(() => setMotifs([]));
    service.searchArtifacts({ ...req(), query: "", allSessions: true }).then(setFiles).catch((e) => setErr(String(e)));
  }, [service, req]);
  // 会话切换 — 选中项/历史属于旧会话，清空后按新 session 重新拉取。
  useEffect(() => { setSel(null); setHistory([]); }, [ctx.sessionId]);

  const options = useMemo(() => filterOptions(facts), [facts]);
  const shownFacts = useMemo(() => filterFacts(facts, filter), [facts, filter]);
  const selFact = sel?.kind === "fact" ? facts.find((f) => factId(f) === sel.id) ?? null : null;
  const selArtifact = sel?.kind === "artifact" ? files.find((a) => a.artifactId === sel.id) ?? null : null;
  const provenance = selFact ? factProvenance(selFact, motifs) : null;
  const map = useMemo(() => memoryMap(shownFacts, selFact, motifs), [shownFacts, selFact, motifs]);

  // 跨台跳转目标 — 数据到达后消费一次；找不到也如实落空（不伪造选中）。
  useEffect(() => {
    const target = pendingTarget;
    if (targetApplied.current || !target || target.planet !== "jupiter" || facts.length === 0) return;
    targetApplied.current = true;
    const hit = facts.find(
      (f) => f.scope === target.scope && f.category === target.category && f.key === target.key,
    );
    if (hit) {
      setTab("memory");
      if (target.view) setView(target.view);
      setSel({ kind: "fact", id: factId(hit) });
    } else {
      setErr(t("jup.target-missing", { key: `${target.category}:${target.key}` }));
    }
  }, [facts, pendingTarget]);

  const setPart = (patch: Partial<FactFilter>) => setFilter((f) => ({ ...f, ...patch }));

  function openProvenanceNode(node: MapNode) {
    if (node.kind === "motif" && node.motif) {
      setOpenTarget({ planet: "pluto", kind: "motif", motifId: node.motif.motifId });
      navigate("/w/pluto");
    } else if (node.kind === "run" && node.runId) {
      ctx.openRun(node.runId, node.sessionId || undefined);
    } else if (node.fact) {
      setSel({ kind: "fact", id: factId(node.fact) });
    }
  }

  const chain = map.focus;

  return (
    <WorkspaceFrame scene={scene} ctx={ctx}>
      <div className="jup">
        <div className="jup-tabs">
          <button className={tab === "memory" ? "on" : ""} onClick={() => setTab("memory")} type="button">{t("jup.tab-memory")}</button>
          <button className={tab === "file" ? "on" : ""} onClick={() => setTab("file")} type="button">{t("jup.tab-file")}</button>
          <button className={tab === "history" ? "on" : ""} onClick={() => { setTab("history"); service.listHistory(req()).then(setHistory).catch((e) => setErr(String(e))); }} type="button">{t("jup.tab-history")}</button>
          <input className="jup-q" onChange={(e) => setPart({ q: e.target.value })} placeholder={t("jup.filter")} value={filter.q} />
        </div>
        <div className="jup-split">
          <section className="jup-list">
            {tab === "memory" ? (
              <>
                <h4 className="ws-mod">{t("jup.facts")}
                  <em>{t("jup.facts-scope")}</em>
                  <button className="jup-cloud-toggle" onClick={() => setView((v) => (v === "map" ? "list" : "map"))} type="button">
                    {view === "map" ? t("jup.view-list") : t("jup.view-map")}
                  </button>
                </h4>
                <div className="jup-filters">
                  <select value={filter.scope} onChange={(e) => setPart({ scope: e.target.value })} title={t("jup.filter-scope")}>
                    <option value="">{t("jup.filter-scope")}</option>
                    {options.scopes.map((s) => <option key={s} value={s}>{s}</option>)}
                  </select>
                  <select value={filter.category} onChange={(e) => setPart({ category: e.target.value })} title={t("jup.filter-category")}>
                    <option value="">{t("jup.filter-category")}</option>
                    {options.categories.map((c) => <option key={c} value={c}>{c}</option>)}
                  </select>
                  <select value={filter.sourceKind} onChange={(e) => setPart({ sourceKind: e.target.value })} title={t("jup.filter-source")}>
                    <option value="">{t("jup.filter-source")}</option>
                    {options.sourceKinds.map((s) => <option key={s} value={s}>{s}</option>)}
                  </select>
                </div>
                {view === "map" && (
                  <div className="jup-map">
                    {chain.nodes.length > 0 && (
                      <div className="jup-chain">
                        {chain.nodes.map((n, i) => (
                          <span className="jup-chain-part" key={n.id}>
                            {i > 0 && <em className="jup-chain-edge">{t(chain.edges[i - 1].label === "from-motif" ? "jup.edge-motif" : "jup.edge-run")}</em>}
                            <button
                              className={`jup-chain-node kind-${n.kind}`}
                              onClick={() => openProvenanceNode(n)}
                              title={n.label}
                              type="button"
                            >{n.label.slice(0, 28)}</button>
                          </span>
                        ))}
                      </div>
                    )}
                    <div className="jup-clusters">
                      {map.clusters.map((c) => (
                        <div className="jup-cluster" key={c.category}>
                          <span className="jup-cluster-label">{c.category}</span>
                          <span className="jup-cluster-nodes">
                            {c.nodes.map((n) => (
                              <button
                                className={`jup-node ${selFact && factId(selFact) === n.id ? "on" : ""}`}
                                key={n.id}
                                onClick={() => setSel({ kind: "fact", id: n.id })}
                                title={`${n.fact?.scope} · ${n.label}`}
                                type="button"
                              />
                            ))}
                          </span>
                        </div>
                      ))}
                    </div>
                    <p className="jup-map-note">{t("jup.map-note")}</p>
                  </div>
                )}
                {view === "list" && shownFacts.map((f) => (
                  <span className={`jup-row ${selFact && factId(selFact) === factId(f) ? "on" : ""}`} key={factId(f)} onClick={() => setSel({ kind: "fact", id: factId(f) })}>
                    <strong>{f.category}:{f.key}</strong><small>{f.value.slice(0, 40)}</small>
                    <i className="jup-forget" title={t("jup.forget-title", { scope: f.scope, key: `${f.category}:${f.key}` })} onClick={(e) => { e.stopPropagation(); void service.forgetFact({ ...req(), category: f.category, key: f.key, scope: f.scope }).then(() => service.listFacts(req()).then(setFacts)).then(() => { setNotice(t("jupiter.forgot")); if (selFact && factId(selFact) === factId(f)) setSel(null); }).catch((x) => setErr(String(x))); }}>✕</i>
                  </span>
                ))}
                {view === "list" && shownFacts.length === 0 && <p className="omni-empty">{facts.length === 0 ? t("jup.no-facts") : t("jup.no-match")}</p>}
                {view === "list" && facts.length > 0 && <p className="omni-empty" style={{ opacity: 0.6 }}>{t("jup.forget-note")}</p>}
              </>
            ) : tab === "history" ? (
              <>
                <h4 className="ws-mod">{t("jup.tab-history")} <em>{t("jup.history-note")}</em></h4>
                {history.filter((h) => !filter.q || h.requestText.includes(filter.q)).map((h) => (
                  <button className="jup-row" key={h.runId}
                    onClick={() => ctx.openRun(h.runId, ctx.sessionId)} type="button">
                    <strong>{h.requestText.slice(0, 42)}</strong>
                    <small>{h.status} · {h.updatedAt.slice(0, 19)}</small>
                    <small>{h.answerText.slice(0, 60)}</small>
                  </button>
                ))}
                {history.length === 0 && <p className="omni-empty">{t("jup.no-history")}</p>}
              </>
            ) : (
              <>
                <h4 className="ws-mod">{t("jup.artifacts")} <em>{t("jup.all-sessions")}</em></h4>
                {files.filter((f) => !filter.q || f.reference.includes(filter.q)).map((f) => (
                  <button className={`jup-row ${selArtifact?.artifactId === f.artifactId ? "on" : ""}`} key={f.artifactId} onClick={() => setSel({ kind: "artifact", id: f.artifactId })} type="button">
                    <strong>{f.reference}</strong><small>{f.runId} · {f.artifactType}</small>
                  </button>
                ))}
              </>
            )}
          </section>
          <aside className="jup-inspect">
            <WorkspaceTasks ctx={ctx} planet="jupiter" />
            <h4 className="ws-mod">{t("jup.access")} <em>{t("jup.grouping")}</em></h4>
            {selFact || selArtifact ? (
              <>
                {accessRows((selFact ?? selArtifact)!).map((row) => (
                  <div className="jup-perm" key={row.label}><span>{row.label}</span><code>{row.value}</code></div>
                ))}
                {selFact && (
                  <>
                    <pre className="jup-detail">{selFact.value}</pre>
                    {provenance && (
                      <div className="jup-provenance">
                        <h4 className="ws-mod">{t("jup.source-head")}</h4>
                        {provenance.kind === "motif" && (
                          <>
                            <button className="jup-row" onClick={() => {
                              setOpenTarget({ planet: "pluto", kind: "motif", motifId: provenance.motif.motifId });
                              navigate("/w/pluto");
                            }} type="button">
                              <strong>{t("jup.edge-motif")}</strong>
                              <small>{provenance.motif.text.slice(0, 40)}</small>
                            </button>
                            {provenance.motif.resolutionRunId && (
                              <button className="jup-row" onClick={() => ctx.openRun(provenance.motif.resolutionRunId, provenance.motif.resolutionSessionId || undefined)} type="button">
                                <strong>{t("jup.edge-run")}</strong>
                                <small>{provenance.motif.resolutionRunId}</small>
                              </button>
                            )}
                          </>
                        )}
                        {provenance.kind === "missing" && (
                          <p className="omni-empty">{t("jup.source-missing", { kind: provenance.sourceKind, ref: provenance.sourceRef })}</p>
                        )}
                        {provenance.kind === "other" && provenance.sourceKind && (
                          <p className="omni-empty">{t("jup.source-raw", { kind: provenance.sourceKind, ref: provenance.sourceRef })}</p>
                        )}
                      </div>
                    )}
                  </>
                )}
                {selArtifact && (
                  <>
                    <pre className="jup-detail">{JSON.stringify(selArtifact, null, 2).slice(0, 900)}</pre>
                    <button className="btn secondary" onClick={() => {
                      const a = selArtifact;
                      const tok = previewGate.next();
                      void service.readArtifact({ sessionId: a.sessionId, runId: a.runId, artifactId: a.artifactId })
                        .then((c) => { if (previewGate.isCurrent(tok)) setPreview(c.result === "ok" ? c.text.slice(0, 1200) : c.result); })
                        .catch((e) => { if (previewGate.isCurrent(tok)) setPreview(String(e instanceof Error ? e.message : e)); });
                    }} type="button">{t("artifact.preview")}</button>
                    {preview && <pre className="jup-detail">{preview}</pre>}
                  </>
                )}
              </>
            ) : <p className="omni-empty">{t("jup.select-item")}</p>}
            {notice && <p className="omni-empty">{notice}</p>}
            {err && <p className="omni-empty" style={{ color: "var(--st-danger,#ff5a4f)" }}>{err}</p>}
          </aside>
        </div>
        <div className="ws-statusbar"><span>{facts.length} FACTS</span><span>{files.length} ARTIFACTS</span><span className="right">jupiter</span></div>
      </div>
    </WorkspaceFrame>
  );
}
