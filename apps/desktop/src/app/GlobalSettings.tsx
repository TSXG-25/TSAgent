import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from "react";
import type { CapabilitySummary, DesktopAgentServiceClient, ModelEntry, ProfileSummary, SettingsSummary, SkillSummary, WorkspaceSummary } from "../types/service";
import type { RunView } from "../types";
import { Icon } from "./ui";
import { PROVIDERS, SettingsForm } from "./settingsForm";
import { t, useLang, setLang, type Lang } from "./i18n";

const CUSTOM_MODEL = "__custom__";

function CodexSettings({ service, initial }: { service: DesktopAgentServiceClient; initial: SettingsSummary }) {
  const [saved, setSaved] = useState(initial);
  const [pct, setPct] = useState(initial.codexMaxUsagePct);
  const [model, setModel] = useState(initial.codexModel);
  const [effort, setEffort] = useState(initial.codexReasoningEffort);
  const [external, setExternal] = useState(initial.codexExternalAccess);
  const [custom, setCustom] = useState(false);
  const [catalog, setCatalog] = useState<Awaited<ReturnType<typeof service.listCodexModels>>>();
  const lookup = useRef<ReturnType<typeof service.listCodexModels> | null>(null);
  useEffect(() => {
    lookup.current ??= service.listCodexModels();
    lookup.current.then(setCatalog, e => setCatalog({ models: [], error: String(e) }));
  }, [service]);

  const models = catalog?.models ?? [];
  const selected = models.find(m => model ? m.id === model : m.isDefault);
  const manual = custom || (!!model && !selected);
  const efforts = selected?.supportedReasoningEfforts.length
    ? selected.supportedReasoningEfforts : ["low", "medium", "high", "xhigh", "max"];
  const changes = {
    ...(pct !== saved.codexMaxUsagePct && { codexMaxUsagePct: pct }),
    ...(model !== saved.codexModel && { codexModel: model }),
    ...(effort !== saved.codexReasoningEffort && { codexReasoningEffort: effort }),
    ...(external !== saved.codexExternalAccess && { codexExternalAccess: external }),
  };
  const [status, setStatus] = useState<"idle" | "saving" | "saved">("idle");
  const [error, setError] = useState("");
  const summary = pct === 0 ? t("settings.codex-paused")
    : pct === 100 ? t("settings.codex-full")
    : t("settings.codex-limit", { pct, reserve: 100 - pct });

  function changeModel(id: string, manualEntry: boolean) {
    setCustom(manualEntry);
    setModel(id);
    const supported = models.find(m => id ? m.id === id : m.isDefault)?.supportedReasoningEfforts;
    if (supported?.length && !supported.includes(effort)) setEffort("");
  }

  async function save() {
    setStatus("saving");
    setError("");
    try {
      const next = await service.updateSettings(changes);
      setSaved(next);
      window.dispatchEvent(new CustomEvent("codex-settings-saved", { detail: next }));
      setStatus("saved");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setStatus("idle");
    }
  }

  return (
    <section className="set-section" aria-labelledby="codex-quota-title"
      onChange={() => { setStatus("idle"); setError(""); }}>
      <h3 id="codex-quota-title">{t("settings.codex-quota")}</h3>
      <label className="field">{t("settings.codex-model")}
        <select disabled={status === "saving"} value={manual ? CUSTOM_MODEL : model}
          onChange={e => changeModel(e.target.value === CUSTOM_MODEL ? "" : e.target.value, e.target.value === CUSTOM_MODEL)}>
          <option value="">{t("settings.codex-default")}</option>
          {models.map(m => <option key={m.id} value={m.id}>{m.id}</option>)}
          <option value={CUSTOM_MODEL}>{t("settings.codex-custom")}</option>
        </select>
      </label>
      {!catalog && <small>{t("settings.loading")}</small>}
      {catalog?.error && <small className="demo-note">{catalog.error}</small>}
      {manual && <input aria-label={t("settings.codex-custom")} placeholder={t("settings.codex-custom")}
        value={model} disabled={status === "saving"} onChange={e => changeModel(e.target.value, true)} />}
      <label className="field">{t("settings.codex-effort")}
        <select value={effort} disabled={status === "saving"} onChange={e => setEffort(e.target.value)}>
          <option value="">{t("settings.codex-auto")}</option>
          {effort && !efforts.includes(effort) && <option disabled value={effort}>{effort}</option>}
          {efforts.map(level => <option key={level}>{level}</option>)}
        </select>
      </label>
      <strong className="field">{summary}</strong>
      <input type="range" min={0} max={100} step={5} value={pct} disabled={status === "saving"}
        aria-labelledby="codex-quota-title" aria-valuetext={summary}
        onChange={e => setPct(e.currentTarget.valueAsNumber)} />
      <p className="demo-note">{t("settings.codex-note")}</p>
      <label>
        <input type="checkbox" checked={external} disabled={status === "saving"}
          onChange={e => setExternal(e.target.checked)} aria-describedby="codex-access-note" />
        {" "}{t("settings.codex-external")}
      </label>
      <small id="codex-access-note" className="demo-note">{t("settings.codex-external-note")}</small>
      {error && <p role="alert" className="omni-empty" style={{ color: "var(--st-danger)" }}>{error}</p>}
      {status === "saved" && <span role="status" className="demo-note">{t("settings.saved")}</span>}
      <button type="button" className="btn primary" disabled={status === "saving" || !Object.keys(changes).length || (manual && !model.trim())} onClick={save}>
        {status === "saving" ? t("settings.saving") : t("settings.codex-save")}
      </button>
    </section>
  );
}

/** Global Settings drawer — §4.2. Reachable from every workspace via the
 *  sidebar gear; provider/model fields are backed by getSettings/updateSettings,
 *  other sections show their partition contract with a not-installed state.
 *  Provider/model state lives in SettingsForm so select/edit events always
 *  write the field the backend saves. */
export default function GlobalSettings({ service, sessionId, onClose, runs = [] }: { service: DesktopAgentServiceClient; sessionId: string; onClose: () => void; runs?: RunView[] }) {
  const lang = useLang();
  const [settings, setSettings] = useState<SettingsSummary | null>(null);
  const [form] = useState(() => new SettingsForm());
  const [, bump] = useReducer((x: number) => x + 1, 0);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [profiles, setProfiles] = useState<ProfileSummary[]>([]);
  const [workspaces, setWorkspaces] = useState<WorkspaceSummary[]>([]);
  const [capabilities, setCapabilities] = useState<CapabilitySummary[]>([]);
  const [skills, setSkills] = useState<SkillSummary[]>([]);

  const [models, setModels] = useState<ModelEntry[]>([]);
  const [regName, setRegName] = useState("");
  const [regProvider, setRegProvider] = useState("ollama");
  const [regModelId, setRegModelId] = useState("");
  const [renaming, setRenaming] = useState<ModelEntry | null>(null);
  const [registrySaving, setRegistrySaving] = useState(false);
  const nameInput = useRef<HTMLInputElement>(null);

  useEffect(() => {
    let stale = false;
    const fail = (e: unknown) => { if (!stale) setError(e instanceof Error ? e.message : String(e)); };
    service.getSettings({
      sessionId,
      }).then((s) => {
      if (stale) return;
      setSettings(s);
      // 恢复已保存的模型而非首项 — 非首项模型重开不再跳回列表头。
      form.load(s);
      bump();
    }).catch(fail);
    service.listProfiles({
      sessionId,
      }).then((p) => { if (!stale) setProfiles(p); }).catch(fail);
    service.listCapabilities({
      sessionId,
      }).then((c) => { if (!stale) setCapabilities(c); }).catch(fail);
    service.listSkills({
      sessionId,
      }).then((s) => { if (!stale) setSkills(s); }).catch(fail);
    service.listWorkspaces({
      sessionId,
      }).then((w) => { if (!stale) setWorkspaces(w); }).catch(fail);
    service.listModelEntries({
      sessionId,
      }).then((m) => { if (!stale) setModels(m); }).catch(fail);
    return () => { stale = true; };
  }, [service, sessionId, form]);

  // Derived, not state — a default `runs = []` prop has a fresh identity
  // every render; setState in an effect keyed on it loops forever.
  const usage = useMemo(() => runs.map((r) => {
    const ev = [...(r.events ?? [])].reverse().find((e) => e.eventType === "token_usage");
    if (!ev?.payload) return null;
    const tokens = Object.fromEntries(
      Object.entries(ev.payload).filter(([, v]) => typeof v === "number"),
    ) as Record<string, number>;
    return { runId: r.runId, tokens };
  }).filter((u): u is { runId: string; tokens: Record<string, number> } => u !== null), [runs]);

  const save = useCallback(async () => {
    setSaving(true); setSaved(false); setError(null);
    try {
      const next = await service.updateSettings({
        sessionId,
        ...form.toSaveRequest(),
      });
      setSettings(next); setSaved(true);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  }, [service, sessionId, form]);

  const loadModels = async () => {
    const [entries, current] = await Promise.all([
      service.listModelEntries({ sessionId }),
      service.getSettings({ sessionId }),
    ]);
    setModels(entries);
    setSettings(current);
  };

  function resetModelForm() {
    setRenaming(null);
    setRegName("");
    setRegModelId("");
  }

  async function saveModel() {
    setError(null); setRegistrySaving(true);
    try {
      await service.upsertModelEntry({
        sessionId,
        entryId: renaming?.entryId,
        displayName: regName.trim(),
        provider: renaming?.provider ?? regProvider,
        modelId: renaming?.modelId ?? regModelId.trim(),
      });
      resetModelForm();
      await loadModels();
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); }
    finally { setRegistrySaving(false); }
  }

  async function setDefault(entryId: string) {
    setError(null);
    try {
      await service.setDefaultModel({ sessionId, entryId });
      await loadModels();
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); }
  }

  async function removeModel(entryId: string) {
    setError(null);
    try {
      await service.deleteModelEntry({ sessionId, entryId });
      if (renaming?.entryId === entryId) resetModelForm();
      await loadModels();
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); }
  }

  return (
    <div className="modal-backdrop" onMouseDown={onClose}>
      <aside className="settings-drawer" role="dialog" aria-modal="true" aria-labelledby="settings-title" onMouseDown={(e) => e.stopPropagation()}>
        <header className="modal-heading">
          <div><h2 id="settings-title">{t("settings.title")}</h2></div>
          <button autoFocus aria-label={t("settings.close")} className="modal-close" onClick={onClose} type="button"><Icon name="x" size={16} /></button>
        </header>

        <section className="set-section">
          <h3>{t("settings.interface")}</h3>
          <div className="field">
            <label htmlFor="studio-language">{t("settings.language")}</label>
            <select id="studio-language" value={lang} onChange={(e) => setLang(e.target.value as Lang)}>
              <option value="zh">中文</option>
              <option value="en">English</option>
            </select>
            <span className="omni-meta">{t("settings.lang-follow")}</span>
          </div>
        </section>

        <section className="set-section">
          <h3>{t("settings.models-providers")}</h3>
          {!settings && !error && <p className="omni-empty">{t("settings.loading")}</p>}
          {settings && (
            <>
              <div className="set-active">
                <span className="st-dot live" />
                <strong>{settings.activeProvider} · {settings.activeModel}</strong>
                <span className="omni-meta">{t("settings.active")}</span>
              </div>
              <div className="field">
                <label>{t("settings.provider")}</label>
                <select value={form.providerId} onChange={(e) => { form.selectProvider(e.target.value); bump(); }}>
                  {settings.providerMode === "llama_cpp" && <option value="llama_cpp">llama_cpp</option>}
                  {PROVIDERS.map((p) => <option key={p.id} value={p.id}>{p.label}</option>)}
                </select>
              </div>
              {form.mode !== "llama_cpp" && (
                <>
                  <div className="field">
                    <label>{t("settings.model")}</label>
                    <select value={form.modelSel} onChange={(e) => { form.selectModel(e.target.value); bump(); }}>
                      {(PROVIDERS.find((p) => p.id === form.providerId)?.models ?? []).map((m) => <option key={m} value={m}>{m}</option>)}
                      <option value="__custom__">custom…</option>
                    </select>
                    {form.modelSel === "__custom__" && (
                      <input value={form.mode === "deepseek" ? form.deepseek : form.ollama} onChange={(e) => { form.editCustomModel(e.target.value); bump(); }} placeholder="model name…" />
                    )}
                  </div>
                  <div className="field">
                    <label>API Base</label>
                    <span className="omni-meta"><code>{form.apiBase}</code> — {t("settings.apibase-note")}</span>
                  </div>
                </>
              )}
            </>
          )}
          {error && <p className="omni-empty" style={{ color: "var(--st-danger,#ff5a4f)" }}>{error}</p>}
          {saved && <p className="omni-empty" style={{ color: "var(--st-ok,#4cc38a)" }}>{t("settings.saved")}</p>}
          <button className="btn primary" disabled={saving || !settings || form.mode === "llama_cpp"} onClick={() => void save()} type="button">
            {saving ? t("settings.saving") : t("settings.save")}
          </button>
          <p className="demo-note">{t("settings.reg-fallback")}</p>
          <p className="demo-note">{t("settings.keys-note")}</p>
        </section>

        {settings && <CodexSettings service={service} initial={settings} />}

        <section className="set-section">
          <h3>{t("settings.registry")}</h3>
          {models.length === 0 && <p className="omni-empty">{t("settings.reg-empty")}</p>}
          {models.length > 0 && (
            <table className="rec-table">
              <thead><tr>
                <th>{t("settings.reg-name")}</th><th>{t("settings.reg-provider")}</th>
                <th>{t("settings.reg-model-id")}</th><th>{t("settings.reg-default")}</th><th />
              </tr></thead>
              <tbody>
                {models.map((m) => (
                  <tr key={m.entryId}>
                    <td>{m.displayName}</td>
                    <td>{m.provider}</td>
                    <td className="mono">{m.modelId}</td>
                    <td>
                      {m.isDefault
                        ? <strong className="reg-default-mark">●</strong>
                        : <button className="btn ghost" onClick={() => void setDefault(m.entryId)} type="button">{t("settings.reg-set-default")}</button>}
                    </td>
                    <td>
                      <button className="btn ghost" disabled={registrySaving} onClick={() => {
                        setRenaming(m);
                        setRegName(m.displayName);
                        nameInput.current?.focus();
                      }} type="button">{t("settings.reg-rename")}</button>
                      <button className="btn ghost" onClick={() => void removeModel(m.entryId)} type="button">{t("settings.reg-delete")}</button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          <div className="field">
            <label htmlFor="settings-model-entry-name">{t("settings.reg-name")}</label>
            <input id="settings-model-entry-name" ref={nameInput} disabled={registrySaving} value={regName} onChange={(e) => setRegName(e.target.value)} placeholder="Qwen 本地" />
          </div>
          <div className="field">
            <label htmlFor="settings-model-entry-provider">{t("settings.reg-provider")}</label>
            <select id="settings-model-entry-provider" disabled={renaming !== null || registrySaving} value={renaming?.provider ?? regProvider} onChange={(e) => setRegProvider(e.target.value)}>
              <option value="ollama">Ollama</option>
              <option value="deepseek">DeepSeek</option>
            </select>
          </div>
          <div className="field">
            <label htmlFor="settings-model-entry-id">{t("settings.reg-model-id")}</label>
            <input id="settings-model-entry-id" disabled={renaming !== null || registrySaving} value={renaming?.modelId ?? regModelId} onChange={(e) => setRegModelId(e.target.value)} placeholder="qwen3:8b" />
          </div>
          <button className="btn" disabled={registrySaving || !regName.trim() || (!renaming && !regModelId.trim())} onClick={() => void saveModel()} type="button">
            {renaming ? t("settings.reg-save-name") : t("settings.reg-add")}
          </button>
          {renaming && <button className="btn ghost" disabled={registrySaving} onClick={resetModelForm} type="button">{t("settings.reg-cancel")}</button>}
          <p className="demo-note">{t("settings.reg-note")}</p>
        </section>

        <section className="set-section">
          <h3>{t("settings.usage")}</h3>
          {usage.length === 0 && <p className="omni-empty">{t("settings.usage-empty")}</p>}
          {usage.length > 0 && (
            <>
              <table className="rec-table usage-table">
                <thead><tr><th>Run</th><th>Prompt</th><th>Completion</th><th>Total</th></tr></thead>
                <tbody>
                  {usage.map((u) => (
                    <tr key={u.runId}>
                      <td className="mono">{u.runId}</td>
                      <td>{u.tokens.prompt_tokens ?? u.tokens.input_tokens ?? "—"}</td>
                      <td>{u.tokens.completion_tokens ?? u.tokens.output_tokens ?? "—"}</td>
                      <td><strong>{u.tokens.total_tokens ?? Object.values(u.tokens).reduce((a, b) => a + b, 0)}</strong></td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <div className="metric-row"><span>{t("settings.usage-total")}</span><strong>
                {usage.reduce((a, u) => a + (u.tokens.total_tokens ?? Object.values(u.tokens).reduce((x, b) => x + b, 0)), 0).toLocaleString()} tokens
              </strong></div>
            </>
          )}
        </section>

        <section className="set-section">
          <h3>{t("settings.creds")}</h3>
          <div className="field"><label>Bilibili SESSDATA</label>
            <input defaultValue={localStorage.getItem("tsa.env.BILI_SESSDATA") ?? ""}
              onBlur={(e) => localStorage.setItem("tsa.env.BILI_SESSDATA", e.target.value)}
              placeholder="SESSDATA cookie — 供 UI 本地持有；后端 sidecar 读 BILI_SESSDATA env，真正生效需写入 .env" type="password" /></div>
          <p className="omni-empty">{t("settings.creds-note")}</p>
        </section>

        <section className="set-section">
          <h3>{t("settings.more")}</h3>
          {profiles.map((p) => (
            <div className="cap-empty" key={p.profileId}><span className="cap-dot live" /><div><strong>{p.displayName || p.profileId}</strong><small>@{p.planetAffinity} · {p.modelRef} · {p.skillRefs.length} skills</small></div></div>
          ))}
          {workspaces.map((w) => (
            <div className="cap-empty" key={w.workspaceId}><span className="cap-dot live" /><div><strong>{w.displayName || w.workspaceId}</strong><small>{w.capabilities.join(", ") || "no caps"}</small></div></div>
          ))}
          {capabilities.map((c) => (
            <div className="cap-empty" key={c.capability}><span className="cap-dot live" /><div><strong>{c.capability}</strong><small>{c.tools.join(", ")}</small></div></div>
          ))}
          {skills.map((s) => (
            <div className="cap-empty" key={s.skillId}><span className="cap-dot live" /><div><strong>{s.name}</strong><small>{s.description}</small></div></div>
          ))}
          {profiles.filter((p) => Object.keys(p.permissionPolicy).length > 0).map((p) => (
            <div className="cap-empty" key={`perm-${p.profileId}`}><span className="cap-dot live" /><div><strong>{p.displayName || p.profileId} permissions</strong><small>{Object.entries(p.permissionPolicy).map(([k, v]) => `${k}=${String(v)}`).join(", ")}</small></div></div>
          ))}
          <div className="cap-empty"><span className="cap-dot live" /><div><strong>Runtime & Diagnostics</strong><small>mode {service.mode} · session {sessionId} · {capabilities.length} capabilities · {skills.length} skills · {profiles.length} profiles</small></div></div>
          {["General", "Memory Policy", "Notifications"].map((s) => (
            <div className="cap-empty" key={s}><span className="cap-dot" /><div><strong>{s}</strong><small>Section registered — surface not installed yet.</small></div></div>
          ))}
        </section>
      </aside>
    </div>
  );
}
