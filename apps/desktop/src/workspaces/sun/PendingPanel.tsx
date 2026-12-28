import { useCallback, useState } from "react";
import { Link } from "react-router-dom";
import { workItemLink } from "../../app/artifactLinks";
import { useInboxQuery } from "./useInboxQuery";
import { t } from "../../app/i18n";
import { Icon } from "../../app/ui";
import type { RunCtx } from "../../app/runCtx";
import type { PendingItem } from "../../types/service";

/** Open the owning item or Run for pending decisions. Only receipt review
 *  and acknowledgment of a final schedule failure are handled inline. */
export default function PendingPanel({ ctx, revision = 0, compact = false, currentTaskId }: { currentTaskId?: string | null; ctx: RunCtx; revision?: number; compact?: boolean }) {
  const { service, sessionId } = ctx;
  const [ackRevision, setAckRevision] = useState(0);
  const query = useCallback(() => service.listPendingItems({ sessionId }), [service, sessionId]);
  const { data, error } = useInboxQuery(query, 10_000, revision + ackRevision);
  const items = (data ?? []).filter(item => !currentTaskId || item.taskId !== currentTaskId);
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
    <details className="omni-pending" open={!compact || !!error}>
      <summary className="omni-pending-title">{t("omni.pending")}<em>{items.length}</em><Icon name="chevron-down" size={14} /></summary>
      {error && <p role="alert">{error}</p>}
      {items.map((item) => (
        <div className={`omni-pending-item ${item.kind}`} key={JSON.stringify([item.kind, item.taskId, item.runId, item.approvalId, item.fireId])}>
          <span className="omni-pending-icon" aria-hidden="true">{item.taskId ? "◇" : item.kind === "approval" ? "⚠" : "✕"}</span>
          <div className="omni-pending-info" title={[item.planet, item.sessionId, item.runId].filter(Boolean).join(" · ")}>
            <strong>{item.title}</strong>
            {item.kind === "work_item_scope" && <small>{t("wi.await-scope")}</small>}
            {item.kind === "work_item_result" && <small>{t("wi.await-result")}</small>}
            {item.detail && <small title={item.detail}>{item.detail.slice(0, 80)}</small>}
          </div>
          {item.taskId && <Link className="btn compact" to={workItemLink(item.taskId, item.runId)}>{t("wi.open")}</Link>}
          {item.runId && !item.taskId && (
            <button className="btn compact" onClick={() => ctx.openRun(item.runId, item.sessionId, {
              planet: item.planet, showApprovals: item.kind === "approval",
            })} type="button">
              {item.kind === "approval" ? t("omni.pending-open") : t("omni.pending-open-run")}
            </button>
          )}
          {item.kind === "schedule_failure" && (
            <button className="btn compact" disabled={busy === item.fireId} onClick={ack(item)} type="button">{t("omni.pending-ack")}</button>
          )}
          {item.kind === "work_item_result" && (
            <button className="btn compact" disabled={busy === item.runId} onClick={ack(item)} type="button">{t("wi.reviewed")}</button>
          )}
        </div>
      ))}
    </details>
  );
}
