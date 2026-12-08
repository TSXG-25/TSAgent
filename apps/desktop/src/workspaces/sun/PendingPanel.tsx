import { useState } from "react";
import { usePoll } from "../../app/usePoll";
import { t } from "../../app/i18n";
import type { RunCtx } from "../../app/runCtx";
import type { PendingItem } from "../../types/service";

/** Omni pending overview — the current user's waiting approvals plus Saturn's
 *  unacknowledged final failures.  Decisions still happen at the
 *  original entry: clicking jumps back to the owning session/run. */
export default function PendingPanel({ ctx }: { ctx: RunCtx }) {
  const { service } = ctx;
  const [items, setItems] = useState<PendingItem[]>([]);
  const [busy, setBusy] = useState("");
  usePoll(() => {
    void service.listPendingItems({ sessionId: ctx.sessionId }).then(setItems).catch(() => undefined);
  }, 10_000, [service, ctx.sessionId]);

  if (items.length === 0) return null;
  const ack = (item: PendingItem) => async () => {
    setBusy(item.fireId);
    try {
      await service.acknowledgeScheduleFire({ sessionId: ctx.sessionId, fireId: item.fireId });
      setItems((list) => list.filter((x) => x.fireId !== item.fireId));
    } catch (error) {
      ctx.reportError(error);
    } finally { setBusy(""); }
  };

  return (
    <section className="omni-pending">
      <h4 className="omni-pending-title">{t("omni.pending")}<em>{items.length}</em></h4>
      {items.map((item) => (
        <div className={`omni-pending-item ${item.kind}`} key={item.approvalId ? `${item.runId}:${item.approvalId}` : item.fireId}>
          <span className="omni-pending-icon">{item.kind === "approval" ? "⚠" : "✕"}</span>
          <div className="omni-pending-info">
            <strong>{item.title}</strong>
            <small>{[item.planet, item.sessionId, item.runId].filter(Boolean).join(" · ")}</small>
            {item.detail && <small title={item.detail}>{item.detail.slice(0, 80)}</small>}
          </div>
          {item.runId && (
            <button className="ven-link" onClick={() => ctx.openRun(item.runId, item.sessionId, {
              planet: item.planet, showApprovals: item.kind === "approval",
            })} type="button">
              {item.kind === "approval" ? t("omni.pending-open") : t("omni.pending-open-run")}
            </button>
          )}
          {item.kind === "schedule_failure" && (
            <button className="ven-link" disabled={busy === item.fireId} onClick={ack(item)} type="button">{t("omni.pending-ack")}</button>
          )}
        </div>
      ))}
    </section>
  );
}
