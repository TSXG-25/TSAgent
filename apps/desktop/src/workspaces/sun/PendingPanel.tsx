import { useCallback, useState } from "react";
import { Link } from "react-router-dom";
import { workItemLink } from "../../app/artifactLinks";
import { useInboxQuery } from "./useInboxQuery";
import { t } from "../../app/i18n";
import type { RunCtx } from "../../app/runCtx";
import type { PendingItem } from "../../types/service";

/** Open the owning item or Run for pending decisions. Only receipt review
 *  and acknowledgment of a final schedule failure are handled inline. */
export default function PendingPanel({ ctx, revision = 0 }: { ctx: RunCtx; revision?: number }) {
  const { service, sessionId } = ctx;
  const [ackRevision, setAckRevision] = useState(0);
  const query = useCallback(() => service.listPendingItems({ sessionId }), [service, sessionId]);
  const { data, error } = useInboxQuery(query, 10_000, revision + ackRevision);
  const items = data ?? [];
  const [busy, setBusy] = useState("");

  if (items.length === 0 && !error) return null;
  const ack = (item: PendingItem) => async () => {
    setBusy(item.fireId || item.runId);
    try {
      if (item.kind === "work_item_result" && item.taskId) {
        await service.reviewWorkItemResult({ taskId: item.taskId, runId: item.runId });
      } else {
        await service.acknowledgeScheduleFire({ sessionId, fireId: item.fireId });
      }
      setAckRevision((n) => n + 1);
    } catch (error) {
      ctx.reportError(error);
    } finally { setBusy(""); }
  };

  return (
    <section className="omni-pending">
      <h4 className="omni-pending-title">{t("omni.pending")}<em>{items.length}</em></h4>
      {error && <p role="alert">{error}</p>}
      {items.map((item) => (
        <div className={`omni-pending-item ${item.kind}`} key={JSON.stringify([item.kind, item.taskId, item.runId, item.approvalId, item.fireId])}>
          <span className="omni-pending-icon" aria-hidden="true">{item.taskId ? "◇" : item.kind === "approval" ? "⚠" : "✕"}</span>
          <div className="omni-pending-info">
            <strong>{item.title}</strong>
            <small>{item.kind === "work_item_scope" ? t("wi.await-scope") : item.kind === "work_item_result" ? `${t("wi.await-result")} · ${item.runId}` : [item.planet, item.sessionId, item.runId].filter(Boolean).join(" · ")}</small>
            {item.detail && <small title={item.detail}>{item.detail.slice(0, 80)}</small>}
          </div>
          {item.taskId && <Link className="ven-link" to={workItemLink(item.taskId, item.runId)}>{t("wi.open")}</Link>}
          {item.runId && !item.taskId && (
            <button className="ven-link" onClick={() => ctx.openRun(item.runId, item.sessionId, {
              planet: item.planet, showApprovals: item.kind === "approval",
            })} type="button">
              {item.kind === "approval" ? t("omni.pending-open") : t("omni.pending-open-run")}
            </button>
          )}
          {item.kind === "schedule_failure" && (
            <button className="ven-link" disabled={busy === item.fireId} onClick={ack(item)} type="button">{t("omni.pending-ack")}</button>
          )}
          {item.kind === "work_item_result" && (
            <button className="ven-link" disabled={busy === item.runId} onClick={ack(item)} type="button">{t("wi.reviewed")}</button>
          )}
        </div>
      ))}
    </section>
  );
}
