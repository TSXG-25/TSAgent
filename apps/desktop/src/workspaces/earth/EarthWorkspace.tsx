import { useCallback, useEffect, useMemo, useState } from "react";
import { SCENES } from "../../app/scenes";
import { WorkspaceFrame } from "../../design-system/WorkspaceFrame";
import { t } from "../../app/i18n";
import type { RunCtx } from "../../app/runCtx";
import type {
  PersonaCore,
  PersonaExpression,
  PersonaSummary,
} from "../../types/service";

/** Earth — persona workbench per plan §Earth.
 *  Left: draft editing (core manual-only, expression layer). Center: stateless
 *  trial chat — writes nothing. Right: published version timeline and pending
 *  expression suggestions with provenance. */

const VERBOSITY_VALUES = ["brief", "standard", "detailed"] as const;
const EMOJI_VALUES = ["never", "rarely", "often"] as const;
const PROACTIVITY_VALUES = ["reactive", "suggestive", "proactive"] as const;

const EXPR_FIELD_LABELS: Record<string, string> = {
  verbosity: "per.field-verbosity",
  tone: "per.field-tone",
  emoji: "per.field-emoji",
  proactivity: "per.field-proactivity",
  avoidances: "per.field-avoidances",
};
const SOURCE_LABELS: Record<string, string> = {
  manual: "per.src-manual",
  suggestion: "per.src-suggestion",
  rollback: "per.src-rollback",
};

const exprFieldLabel = (key: string): string =>
  t((EXPR_FIELD_LABELS[key] ?? "per.field-verbosity") as Parameters<typeof t>[0]);

export default function EarthWorkspace({ ctx }: { ctx: RunCtx }) {
  const scene = SCENES[3];
  const sessionId = ctx.sessionId;

  const [persona, setPersona] = useState<PersonaSummary | null>(null);
  const [core, setCore] = useState<PersonaCore | null>(null);
  const [expression, setExpression] = useState<PersonaExpression | null>(null);
  const [trial, setTrial] = useState<{ role: string; content: string }[]>([]);
  const [trialInput, setTrialInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const p = await ctx.service.getPersona({ sessionId });
      setPersona(p);
      setCore((prev) => prev ?? p.draftCore);
      setExpression((prev) => prev ?? p.draftExpression);
      setError(null);
    } catch (err) {
      setError(String(err instanceof Error ? err.message : err));
    }
  }, [ctx.service, sessionId]);
  useEffect(() => { void refresh(); }, [refresh]);

  const dirty = useMemo(() => {
    if (!persona || !core || !expression) return false;
    return (
      JSON.stringify(core) !== JSON.stringify(persona.draftCore) ||
      JSON.stringify(expression) !== JSON.stringify(persona.draftExpression)
    );
  }, [persona, core, expression]);

  const run = useCallback(async (fn: () => Promise<PersonaSummary>) => {
    setBusy(true); setError(null);
    try {
      const p = await fn();
      setPersona(p);
      setCore(p.draftCore);
      setExpression(p.draftExpression);
    } catch (err) {
      setError(String(err instanceof Error ? err.message : err));
    } finally { setBusy(false); }
  }, []);

  const sendTrial = useCallback(async () => {
    const message = trialInput.trim();
    if (!message || !core || !expression) return;
    setBusy(true); setError(null);
    try {
      const { reply } = await ctx.service.trialPersona({
        sessionId, core, expression, message, history: trial,
      });
      setTrial((prev) => [
        ...prev,
        { role: "user", content: message },
        { role: "assistant", content: reply },
      ]);
      setTrialInput("");
    } catch (err) {
      setError(String(err instanceof Error ? err.message : err));
    } finally { setBusy(false); }
  }, [ctx.service, sessionId, core, expression, trial, trialInput]);

  const openProvenance = useCallback((sessionRef: string, runId: string) => {
    if (sessionRef) ctx.selectSession(sessionRef);
    if (runId) ctx.openRun(runId, sessionRef || undefined);
  }, [ctx]);

  if (!core || !expression) {
    return (
      <WorkspaceFrame scene={scene} ctx={ctx}>
        <div className="earth-loading">{error ?? t("per.loading")}</div>
      </WorkspaceFrame>
    );
  }

  const pending = persona?.suggestions.filter((s) => s.status === "PENDING") ?? [];

  const editField = (label: string, input: React.ReactNode) => (
    <label className="earth-field" key={label}>
      <span>{label}</span>
      {input}
    </label>
  );

  return (
    <WorkspaceFrame scene={scene} ctx={ctx}>
      <div className="earth-grid">
        <section className="earth-edit">
          <div className="ws-mod">{t("per.core")}</div>
          {editField(t("per.name"), (
            <input value={core.name} onChange={(e) => setCore({ ...core, name: e.target.value })} />
          ))}
          {editField(t("per.address"), (
            <input value={core.address} onChange={(e) => setCore({ ...core, address: e.target.value })} />
          ))}
          {editField(t("per.personality"), (
            <textarea rows={5} value={core.personality} onChange={(e) => setCore({ ...core, personality: e.target.value })} />
          ))}
          <div className="ws-mod">{t("per.expr")} <em className="earth-hint">{t("per.expr-hint")}</em></div>
          {editField(t("per.verbosity"), (
            <select value={expression.verbosity} onChange={(e) => setExpression({ ...expression, verbosity: e.target.value })}>
              {VERBOSITY_VALUES.map((v) => <option key={v} value={v}>{t(`per.val-${v}`)}</option>)}
            </select>
          ))}
          {editField(t("per.tone"), (
            <input value={expression.tone} placeholder={t("per.tone-ph")} onChange={(e) => setExpression({ ...expression, tone: e.target.value })} />
          ))}
          {editField(t("per.emoji"), (
            <select value={expression.emoji} onChange={(e) => setExpression({ ...expression, emoji: e.target.value })}>
              {EMOJI_VALUES.map((v) => <option key={v} value={v}>{t(`per.val-emoji-${v}`)}</option>)}
            </select>
          ))}
          {editField(t("per.proactivity"), (
            <select value={expression.proactivity} onChange={(e) => setExpression({ ...expression, proactivity: e.target.value })}>
              {PROACTIVITY_VALUES.map((v) => <option key={v} value={v}>{t(`per.val-pro-${v}`)}</option>)}
            </select>
          ))}
          {editField(t("per.avoidances"), (
            <input value={expression.avoidances} placeholder={t("per.avoidances-ph")} onChange={(e) => setExpression({ ...expression, avoidances: e.target.value })} />
          ))}
          <div className="earth-actions">
            <button
              className="btn"
              disabled={busy || !dirty}
              onClick={() => void run(() => ctx.service.savePersonaDraft({ sessionId, core, expression }))}
              type="button"
            >{t("per.save")}</button>
            <button
              className="btn primary"
              disabled={busy}
              onClick={() => void run(() => ctx.service.publishPersona({ sessionId, core, expression }))}
              type="button"
            >{t("per.publish")}</button>
            {dirty && <em className="earth-dirty">{t("per.dirty")}</em>}
          </div>
          {error && <p className="omni-empty">{error}</p>}
        </section>

        <section className="earth-trial">
          <div className="ws-mod">{t("per.trial")} <em className="earth-hint">{t("per.trial-hint")}</em></div>
          <div className="earth-trial-log">
            {trial.length === 0 && <p className="omni-empty">{t("per.trial-empty")}</p>}
            {trial.map((m, i) => (
              <div className={`earth-msg ${m.role}`} key={i}>{m.content}</div>
            ))}
          </div>
          <div className="earth-trial-input">
            <input
              value={trialInput}
              placeholder={t("per.trial-ph")}
              onChange={(e) => setTrialInput(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter") void sendTrial(); }}
            />
            <button className="btn" disabled={busy || !trialInput.trim()} onClick={() => void sendTrial()} type="button">{t("per.send")}</button>
          </div>
        </section>

        <aside className="earth-versions">
          {pending.length > 0 && (
            <section className="earth-suggestions">
              <div className="ws-mod">{t("per.suggestions")} <em>{pending.length}</em></div>
              {pending.map((s) => (
                <div className="earth-suggestion" key={s.suggestionId}>
                  {s.changedFields.map((f) => (
                    <div className="earth-diff" key={f}>
                      <span className="earth-diff-field">{exprFieldLabel(f)}</span>
                      <span className="earth-diff-before">
                        {persona?.published?.expression?.[f as keyof PersonaExpression] ?? "—"}
                      </span>
                      <span className="earth-diff-arrow">→</span>
                      <span className="earth-diff-after">{String(s.expression[f as keyof PersonaExpression] ?? "")}</span>
                    </div>
                  ))}
                  <blockquote className="earth-quote">{s.quote}</blockquote>
                  {s.runId && (
                    <button className="btn ghost" onClick={() => openProvenance(s.sessionId, s.runId)} type="button">
                      {t("per.open-run")}
                    </button>
                  )}
                  <div className="earth-actions">
                    <button
                      className="btn primary"
                      disabled={busy}
                      onClick={() => void run(() => ctx.service.respondPersonaSuggestion({ sessionId, suggestionId: s.suggestionId, accept: true }))}
                      type="button"
                    >{t("per.accept")}</button>
                    <button
                      className="btn"
                      disabled={busy}
                      onClick={() => void run(() => ctx.service.respondPersonaSuggestion({ sessionId, suggestionId: s.suggestionId, accept: false }))}
                      type="button"
                    >{t("per.reject")}</button>
                  </div>
                </div>
              ))}
            </section>
          )}
          <div className="ws-mod">{t("per.versions")} <em>{persona?.versions.length ?? 0}</em></div>
          {(persona?.versions ?? []).map((v, i) => (
            <div className="earth-version" key={v.versionId}>
              <div className="earth-version-head">
                <strong>{v.core.name || "—"}</strong>
                <em className={`verd src-${v.source}`}>
                  {t((SOURCE_LABELS[v.source] ?? "per.src-manual") as Parameters<typeof t>[0])}
                </em>
                {i === 0 && <em className="verd current">{t("per.current")}</em>}
              </div>
              <small>{v.publishedAt.slice(0, 19).replace("T", " ")}{v.note ? ` · ${v.note}` : ""}</small>
              {i > 0 && (
                <button
                  className="btn ghost"
                  disabled={busy}
                  onClick={() => void run(() => ctx.service.rollbackPersona({ sessionId, versionId: v.versionId }))}
                  type="button"
                >{t("per.rollback")}</button>
              )}
            </div>
          ))}
          {persona && persona.versions.length === 0 && (
            <p className="omni-empty">{t("per.no-versions")}</p>
          )}
        </aside>
      </div>
    </WorkspaceFrame>
  );
}
