import { useCallback, useEffect, useState } from "react";
import { usePoll } from "../../app/usePoll";
import { SCENES } from "../../app/scenes";
import { WorkspaceFrame } from "../../design-system/WorkspaceFrame";
import AgentComposer from "../../app/AgentComposer";
import { t } from "../../app/i18n";
import type { RunCtx } from "../../app/runCtx";
import { useWorkspaceCurrentRun } from "../../app/workspaceSelection";
import { WorkspaceTasks } from "../../app/WorkspaceTasks";
import type { ScheduleFireSummary, ScheduleSummary } from "../../types/service";
import {
  DEFAULT_FORM, fireKindLabel, fireStatusLabel, formToTrigger,
  triggerLabel, triggerToForm, weekdayLabel, type TriggerForm,
} from "../../app/saturnSchedule";

const PLANETS = ["sun","mercury","venus","earth","mars","jupiter","saturn","uranus","neptune","pluto"];

function TriggerInputs({ form, setForm }: { form: TriggerForm; setForm: (p: Partial<TriggerForm>) => void }) {
  return (
    <>
      <select className="chron-in" onChange={(e) => setForm({ kind: e.target.value as TriggerForm["kind"] })} value={form.kind}>
        <option value="interval">{t("sat.kind-interval")}</option>
        <option value="daily">{t("sat.kind-daily")}</option>
        <option value="weekdays">{t("sat.kind-weekdays")}</option>
        <option value="weekly">{t("sat.kind-weekly")}</option>
      </select>
      {form.kind === "interval" ? (
        <input className="chron-in chron-min" onChange={(e) => setForm({ minutes: e.target.value })} title={t("sat.mins-title")} type="number" step="any" value={form.minutes} />
      ) : (
        <input className="chron-in chron-min" onChange={(e) => setForm({ time: e.target.value })} type="time" value={form.time} />
      )}
      {form.kind === "weekly" && (
        <span className="chron-dow">
          {[1, 2, 3, 4, 5, 6, 0].map((d) => (
            <button className={form.weekdays.includes(d) ? "on" : ""} key={d}
              onClick={() => setForm({ weekdays: form.weekdays.includes(d) ? form.weekdays.filter((x) => x !== d) : [...form.weekdays, d] })}
              type="button">{weekdayLabel(d)}</button>
          ))}
        </span>
      )}
    </>
  );
}

/** Chronos — schedule board + per-schedule fire history. */
export default function SaturnWorkspace({ ctx }: { ctx: RunCtx }) {
  const { service } = ctx;
  const currentRun = useWorkspaceCurrentRun(ctx, "saturn");
  const scene = SCENES[6];
  const [schedules, setSchedules] = useState<ScheduleSummary[]>([]);
  // 选中只存 id —— 详情始终从最新列表派生。
  const [selId, setSelId] = useState("");
  const sel = schedules.find((s) => s.scheduleId === selId) ?? null;
  const [fires, setFires] = useState<ScheduleFireSummary[]>([]);
  const [err, setErr] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [planet, setPlanet] = useState("");
  const [form, setFormState] = useState<TriggerForm>(DEFAULT_FORM);
  const [retryMax, setRetryMax] = useState("0");
  const [retrySecs, setRetrySecs] = useState("60");
  const [editing, setEditing] = useState<ScheduleSummary | null>(null);
  const [creating, setCreating] = useState(false);
  const setForm = (p: Partial<TriggerForm>) => setFormState((f) => ({ ...f, ...p }));

  const req = useCallback(() => ({ sessionId: ctx.sessionId }), [ctx.sessionId]);
  const refresh = useCallback(async () => {
    try { setSchedules(await service.listSchedules(req())); } catch (e) { setErr(String(e)); }
  }, [service, req]);
  usePoll(() => void refresh(), 10_000, [refresh]);
  useEffect(() => {
    if (!selId) { setFires([]); return; }
    let current = true;
    void service.listScheduleFires({ ...req(), scheduleId: selId }).then(
      (rows) => { if (current) setFires(rows); },
      (e) => { if (current) setErr(String(e)); },
    );
    return () => { current = false; };
  }, [service, req, selId, schedules]);

  async function act(fn: () => Promise<unknown>) {
    try { await fn(); await refresh(); } catch (e) { setErr(String(e)); }
  }
  const toggle = (s: ScheduleSummary) => act(() => service.updateSchedule({ ...req(), scheduleId: s.scheduleId, status: s.status === "ACTIVE" ? "PAUSED" : "ACTIVE" }));
  const remove = (s: ScheduleSummary) => act(() => service.updateSchedule({ ...req(), scheduleId: s.scheduleId, status: "DELETED" }));
  const runNow = (s: ScheduleSummary) => act(() => service.runScheduleNow({ ...req(), scheduleId: s.scheduleId }));
  const refire = (s: ScheduleSummary) => runNow(s);

  function startEdit() {
    if (!sel) return;
    setText(sel.requestText); setPlanet(sel.targetPlanet);
    setFormState(triggerToForm(sel.trigger, sel.intervalSeconds));
    setRetryMax(String(sel.retryMax)); setRetrySecs(String(sel.retryIntervalSeconds));
    setEditing(sel);
  }

  function resetForm() {
    setEditing(null);
    setText(""); setPlanet(""); setFormState(DEFAULT_FORM);
    setRetryMax("0"); setRetrySecs("60");
  }

  async function submit() {
    const trigger = formToTrigger(form);
    if (!text.trim() || !trigger) { setErr(t("sat.err-input")); return; }
    setCreating(true); setErr(null);
    try {
      if (editing) {
        const original = formToTrigger(triggerToForm(editing.trigger, editing.intervalSeconds));
        const changes = {
          ...(text.trim() !== editing.requestText ? { requestText: text.trim() } : {}),
          ...(JSON.stringify(trigger) !== JSON.stringify(original) ? { trigger } : {}),
          ...(Number(retryMax) !== editing.retryMax ? { retryMax: Math.max(0, Math.round(Number(retryMax) || 0)) } : {}),
          ...(Number(retrySecs) !== editing.retryIntervalSeconds ? { retryIntervalSeconds: Math.max(1, Math.round(Number(retrySecs) || 60)) } : {}),
          ...(planet !== editing.targetPlanet ? { targetPlanet: planet } : {}),
        };
        if (Object.keys(changes).length) {
          await service.updateSchedule({ ...req(), scheduleId: editing.scheduleId, ...changes });
        }
      } else {
        await service.createSchedule({
          ...req(), sessionId: ctx.sessionId, requestText: text.trim(), trigger,
          retryMax: Math.max(0, Math.round(Number(retryMax) || 0)),
          retryIntervalSeconds: Math.max(1, Math.round(Number(retrySecs) || 60)),
          ...(planet ? { targetPlanet: planet } : {}),
        });
      }
      resetForm();
      await refresh();
    } catch (e) { setErr(String(e)); } finally { setCreating(false); }
  }

  return (
    <WorkspaceFrame scene={scene}>
      <div className="chron">
        <div className="chron-create">
          <input className="chron-in" onChange={(e) => setText(e.target.value)} placeholder={t("sat.ph-task")} value={text} />
          <TriggerInputs form={form} setForm={setForm} />
          <input className="chron-in chron-min" onChange={(e) => setRetryMax(e.target.value)} title={t("sat.retry-max-title")} type="number" value={retryMax} />
          <input className="chron-in chron-min" onChange={(e) => setRetrySecs(e.target.value)} title={t("sat.retry-secs-title")} type="number" value={retrySecs} />
          <select className="chron-in chron-pl" onChange={(e) => setPlanet(e.target.value)} value={planet}>
            <option value="">{t("sat.ph-planet")}</option>
            {PLANETS.map((w) => <option key={w} value={w}>{w}</option>)}
          </select>
          <button className="lab-run" disabled={creating} onClick={() => void submit()} type="button">{editing ? t("sat.save") : t("sat.create")}</button>
          {editing && <button className="btn secondary" disabled={creating} onClick={resetForm} type="button">{t("sat.cancel")}</button>}
        </div>
        {err && <p className="chron-err">{err}</p>}
        <div className="chron-board">
          {schedules.map((s) => (
            <button className={`chron-card ${s.status.toLowerCase()} ${sel?.scheduleId === s.scheduleId ? "on" : ""}`} key={s.scheduleId}
              disabled={!!editing} onClick={() => { if (s.scheduleId !== selId) setFires([]); setSelId(s.scheduleId); }} type="button">
              <span className={`chron-dot ${s.status.toLowerCase()}`} />
              <strong>{s.requestText.slice(0, 30)}{s.requestText.length > 30 ? "…" : ""}</strong>
              <small>{triggerLabel(s)}{s.targetPlanet ? ` · ${s.targetPlanet}` : ""}{s.retryMax > 0 ? ` · ↻${s.retryMax}` : ""}</small>
              <em>{s.status}</em>
            </button>
          ))}
          {schedules.length === 0 && <div className="empty-state"><p>{t("sat.empty")}</p></div>}
        </div>
        <aside className="chron-side">
          {currentRun && (
            <div className="ws-hud"><span className="hud-mark">◈</span>
              <div className="ws-hud-info"><strong>Chronos</strong>
                <small><code>{currentRun.runId}</code> · {currentRun.status}</small></div>
            </div>
          )}
          <h4 className="ws-mod">{t("sat.report")}
            <em title={t("sat.active-total")}>{schedules.filter((x) => x.status === "ACTIVE").length} / {schedules.length}</em>
          </h4>
          {sel ? (
            <div className="chron-detail">
              <div className="ven-meta"><span>{t("sat.label-task")}</span><code>{sel.requestText}</code></div>
              <div className="ven-meta"><span>{t("sat.label-interval")}</span><code>{triggerLabel(sel)}</code></div>
              <div className="ven-meta"><span>{t("sat.label-target")}</span><code>@{sel.targetPlanet || "—"}</code></div>
              <div className="ven-meta"><span>{t("sat.label-retry")}</span><code>{sel.retryMax > 0 ? t("sat.retry-desc", { n: sel.retryMax, s: sel.retryIntervalSeconds }) : t("sat.retry-off")}</code></div>
              <div className="ven-meta"><span>{t("saturn.next-fire")}</span><code>{sel.nextFireAt ? new Date(sel.nextFireAt).toLocaleString() : "—"}</code></div>
              <div className="chron-actions">
                <button className="btn secondary" onClick={() => void runNow(sel)} type="button">{t("sat.run-now")}</button>
                <button className="btn secondary" disabled={!!editing || creating} onClick={startEdit} type="button">{t("sat.edit")}</button>
                <button className="btn secondary" onClick={() => void toggle(sel)} type="button">{sel.status === "ACTIVE" ? t("sat.pause") : t("sat.resume")}</button>
                <button className="btn danger" disabled={!!editing} onClick={() => void remove(sel)} type="button">{t("sat.delete")}</button>
              </div>
              <h5 className="ws-mod">{t("sat.fires")}</h5>
              <ul className="chron-fires" aria-label={t("sat.fires")}>
                {fires.map((f) => (
                  <li className={`fire-${f.status.toLowerCase()}`} key={f.fireId}>
                    <div className="chron-fire-meta">
                      <span>{fireKindLabel(f.kind)}{f.attempt > 1 ? ` ×${f.attempt}` : ""}</span>
                      <strong>{fireStatusLabel(f.status)}</strong>
                    </div>
                    {f.firedAt && <time dateTime={f.firedAt}>{new Date(f.firedAt).toLocaleString()}</time>}
                    {f.error && <span className="chron-fire-error" title={f.error}>{f.error}</span>}
                    <div className="chron-fire-actions">
                      {(f.runs.length ? f.runs : f.runId ? [f.runId] : []).map((runId) => (
                        <button key={runId} className="btn compact" title={runId} onClick={() => ctx.openRun(runId, f.sessionId, { planet: "sun" })} type="button">
                          {t("sat.open-run")} {runId}
                        </button>
                      ))}
                      {(f.status === "FAILED" || f.status === "CANCELLED") && (
                        <button className="btn compact" onClick={() => void refire(sel)} type="button">{t("sat.refire")}</button>
                      )}
                    </div>
                  </li>
                ))}
                {fires.length === 0 && <li className="omni-empty">{t("sat.fires-empty")}</li>}
              </ul>
            </div>
          ) : <p className="omni-empty">{t("sat.pick")}</p>}
          <AgentComposer ctx={ctx} planet="saturn" placeholder={t("sat.composer-ph")} />
          <WorkspaceTasks ctx={ctx} planet="saturn" />
        </aside>
      </div>
    </WorkspaceFrame>
  );
}
