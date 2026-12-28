import { isChatSession } from "../../app/sessionWorkspace";
import { useState } from "react";
import { Icon, rel } from "../../app/ui";
import { t } from "../../app/i18n";
import type { RunCtx } from "../../app/runCtx";
import type { SessionSummary } from "../../types/service";

interface Props {
  ctx: RunCtx;
  sessions: SessionSummary[];
  titleOf: (sid: string, latestRunId?: string) => string;
  onNewSession: () => Promise<SessionSummary>;
  onSessionsChanged: () => void;
}

export default function SessionRail({ ctx, sessions, titleOf, onNewSession, onSessionsChanged }: Props) {
  const [expanded, setExpanded] = useState(false);
  const [query, setQuery] = useState("");
  const [removing, setRemoving] = useState("");
  const [busy, setBusy] = useState(false);
  const key = query.trim().toLocaleLowerCase();

  async function remove(sid: string) {
    setBusy(true);
    try {
      await ctx.service.deleteSession({ sessionId: sid });
      if (sid === ctx.sessionId) {
        const next = sessions.find((s) => s.sessionId !== sid && isChatSession(s));
        if (next) ctx.selectSession(next.sessionId);
        else await onNewSession();
      }
      onSessionsChanged();
      setRemoving("");
    } catch (error) { ctx.reportError(error); }
    finally { setBusy(false); }
  }

  const filtered = sessions.filter(s => isChatSession(s) && titleOf(s.sessionId, s.latestRunId).toLocaleLowerCase().includes(key));
  return <aside className="omni-rail chat-rail" aria-label={t("sun.sessions")}>
    <button className="session-disclosure" type="button" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
      {t("sun.sessions")}<Icon name="chevron-down" size={15} />
    </button>
    <div className="omni-rail-top">
      <button type="button" className="btn chat-new" disabled={busy} onClick={() => {
        setQuery(""); setRemoving(""); setExpanded(false);
        void onNewSession().catch(ctx.reportError);
      }}><Icon name="plus" size={15} /> {t("sun.new-chat")}</button>
      <label className="omni-search">
        <Icon name="search" size={13} />
        <input type="search" aria-label={t("sun.search-sessions")} placeholder={t("sun.search-sessions")}
          value={query} onChange={(e) => { setQuery(e.target.value); setRemoving(""); }} />
      </label>
    </div>
    <div className="omni-sess-scroll">
      {filtered.map(s => {
        const sid = s.sessionId;
        const title = titleOf(sid, s.latestRunId);
        if (sid === removing) return <div key={sid} className="chat-remove">
          <p>{t("sun.delete-session-q", { title })}</p>
          <button type="button" className="btn compact" disabled={busy} onClick={() => setRemoving("")}>{t("common.cancel")}</button>
          <button type="button" className="btn compact" disabled={busy} onClick={() => void remove(sid)}>{t("common.delete")}</button>
        </div>;
        return <div className="chat-row" key={sid}>
          <button className={sid === ctx.sessionId ? "omni-sess3 on" : "omni-sess3"} type="button"
            aria-current={sid === ctx.sessionId} disabled={busy} onClick={() => {
              setExpanded(false); setRemoving(""); ctx.selectSession(sid);
            }}>
            <span className="omni-sess-info">
              <strong>{title}</strong>
              <small>{rel(s.latestUpdatedAt || s.createdAt)}</small>
            </span>
          </button>
          <button className="omni-sess-del" aria-label={t("sun.delete-session")} title={t("sun.delete-session")}
            type="button" disabled={busy} onClick={() => setRemoving(sid)}><Icon name="x" size={12} /></button>
        </div>;
      })}
      {filtered.length === 0 && key && <p className="omni-empty">{t("sun.no-matching")}</p>}
    </div>
  </aside>;
}
