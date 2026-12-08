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
        <input className="chron-in chron-min" onChange={(e) => setForm({ minutes: e.target.value })} title={t("sat.mins-title")} type="number" value={form.minutes} />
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
  const [editing, setEditing] = useState(false);
  const [creating, setCreating] = useState(false);
  const setForm = (p: Partial<TriggerForm>) => setFormState((f) => ({ ...f, ...p }));

  const req = useCallback(() => ({ sessionId: ctx.sessionId }), [ctx.sessionId]);
  const refresh = useCallback(async () => {
    try { setSchedules(await service.listSchedules(req())); } catch (e) { setErr(String(e)); }
  }, [service, req]);
  usePoll(() => void refresh(), 10_000, [refresh]);
  useEffect(() => {
    if (!selId) { setFires([]); return; }
    void service.listScheduleFires({ ...req(), scheduleId: selId }).then(setFires).catch((e) => setErr(String(e)));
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
    setEditing(true);
  }

  async function submit() {
    const trigger = formToTrigger(form);
    if (!text.trim() || !trigger) { setErr(t("sat.err-input")); return; }
    setCreating(true); setErr(null);
    try {
      if (editing && sel) {
        // 只发送实际变更的字段 —— 表单按分钟取整，未动的触发规则
        // 原样留在后端（例如 90 秒间隔不会被写成 120 秒）。
        const current = sel.trigger ?? { kind: "interval" as const, seconds: sel.intervalSeconds };
        const noChange = text.trim() === sel.requestText
          && JSON.stringify(trigger) === JSON.stringify(current)
          && Number(retryMax) === sel.retryMax
          && Number(retrySecs) === sel.retryIntervalSeconds
          && planet === sel.targetPlanet;
        if (noChange) { setEditing(false); setCreating(false); return; }
        await service.updateSchedule({
          ...req(), scheduleId: sel.scheduleId,
          ...(text.trim() !== sel.requestText ? { requestText: text.trim() } : {}),
          ...(JSON.stringify(trigger) !== JSON.stringify(current) ? { trigger } : {}),
          ...(Number(retryMax) !== sel.retryMax ? { retryMax: Math.max(0, Math.round(Number(retryMax) || 0)) } : {}),
          ...(Number(retrySecs) !== sel.retryIntervalSeconds ? { retryIntervalSeconds: Math.max(1, Math.round(Number(retrySecs) || 60)) } : {}),
          ...(planet !== sel.targetPlanet ? { targetPlanet: planet } : {}),
        });
      } else {
        await service.createSchedule({
          ...req(), sessionId: ctx.sessionId, requestText: text.trim(), trigger,
          retryMax: Math.max(0, Math.round(Number(retryMax) || 0)),
          retryIntervalSeconds: Math.max(1, Math.round(Number(retrySecs) || 60)),
          ...(planet ? { targetPlanet: planet } : {}),
        });
      }
      setText(""); setPlanet(""); setFormState(DEFAULT_FORM); setEditing(false);
      await refresh();
    } catch (e) { setErr(String(e)); } finally { setCreating(false); }
  }

  return (
    <WorkspaceFrame scene={scene} ctx={ctx}>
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
          {editing && <button className="btn secondary" onClick={() => { setEditing(false); setText(""); setFormState(DEFAULT_FORM); }} type="button">{t("sat.cancel")}</button>}
        </div>
        {err && <p className="chron-err">{err}</p>}
        <div className="chron-board">
          {schedules.map((s) => (
            <button className={`chron-card ${s.status.toLowerCase()} ${sel?.scheduleId === s.scheduleId ? "on" : ""}`} key={s.scheduleId}
              onClick={() => setSelId(s.scheduleId)} type="button">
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
          <h4 className="ws-mod">{t("sat.report")}</h4>
          {sel ? (
            <div className="chron-detail">
              <div className="ven-meta"><span>{t("sat.label-task")}</span><code>{sel.requestText}</code></div>
              <div className="ven-meta"><span>{t("sat.label-interval")}</span><code>{triggerLabel(sel)}</code></div>
              <div className="ven-meta"><span>{t("sat.label-target")}</span><code>@{sel.targetPlanet || "—"}</code></div>
              <div className="ven-meta"><span>{t("sat.label-retry")}</span><code>{sel.retryMax > 0 ? t("sat.retry-desc", { n: sel.retryMax, s: sel.retryIntervalSeconds }) : t("sat.retry-off")}</code></div>
              <div className="ven-meta"><span>{t("saturn.next-fire")}</span><code>{sel.nextFireAt ? new Date(sel.nextFireAt).toLocaleString() : "—"}</code></div>
              <div className="chron-actions">
                <button className="btn secondary" onClick={() => void runNow(sel)} type="button">{t("sat.run-now")}</button>
                <button className="btn secondary" onClick={startEdit} type="button">{t("sat.edit")}</button>
                <button className="btn secondary" onClick={() => void toggle(sel)} type="button">{sel.status === "ACTIVE" ? t("sat.pause") : t("sat.resume")}</button>
                <button className="btn danger" onClick={() => void remove(sel)} type="button">{t("sat.delete")}</button>
              </div>
              <h5 className="ws-mod">{t("sat.fires")}</h5>
              <table className="chron-fires">
                <tbody>
                  {fires.map((f) => (
                    <tr className={`fire-${f.status.toLowerCase()}`} key={f.fireId}>
                      <td>{fireKindLabel(f.kind)}{f.attempt > 1 ? ` ×${f.attempt}` : ""}</td>
                      <td>{fireStatusLabel(f.status)}{f.error ? <small title={f.error}> · {f.error.slice(0, 40)}</small> : null}</td>
                      <td>{f.firedAt ? new Date(f.firedAt).toLocaleString() : "—"}</td>
                      <td>
                        {(f.runs.length ? f.runs : f.runId ? [f.runId] : []).map((runId) => (
                          <div key={runId}>
                            <button className="ven-link" onClick={() => ctx.openRun(runId, f.sessionId, { planet: "sun" })} type="button">
                              {t("sat.open-run")} {runId}
                            </button>
                          </div>
                        ))}
                        {(f.status === "FAILED" || f.status === "CANCELLED") && (
                          <button className="ven-link" onClick={() => void refire(sel)} type="button">{t("sat.refire")}</button>
                        )}
                      </td>
                    </tr>
                  ))}
                  {fires.length === 0 && <tr><td className="omni-empty">{t("sat.fires-empty")}</td></tr>}
                </tbody>
              </table>
            </div>
          ) : <p className="omni-empty">{t("sat.pick")}</p>}
          <AgentComposer ctx={ctx} planet="saturn" placeholder={t("sat.composer-ph")} />
          <WorkspaceTasks ctx={ctx} planet="saturn" />
          <div className="ws-statusbar"><span>{schedules.filter((x) => x.status === "ACTIVE").length} ACTIVE</span><span>{schedules.length} SCHEDULES</span><span className="right">saturn</span></div>
        </aside>
      </div>
    </WorkspaceFrame>
  );
}
