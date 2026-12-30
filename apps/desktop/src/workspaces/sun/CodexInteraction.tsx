import { useCallback, useState } from "react";
import { t } from "../../app/i18n";
import type { RunCtx } from "../../app/runCtx";
import type { ApprovalSummary, WorkItemAttempt } from "../../types/service";
import { useInboxQuery } from "./useInboxQuery";

type Question = {
  id: string; header: string; question: string; isOther?: boolean; isSecret?: boolean;
  options?: { label: string; description: string }[] | null;
};

function QuestionField({ question: q, index }: { question: Question; index: number }) {
  const [other, setOther] = useState(!q.options?.length || !!q.isSecret);
  return <fieldset>
    <legend>{q.header} · {q.question}</legend>
    {!q.isSecret && <div className="wi-options">
      {q.options?.map(option => <label className="wi-option" key={option.label}>
        <input type="radio" required name={String(index)} value={option.label} onChange={() => setOther(false)} />
        {option.label} <small>{option.description}</small>
      </label>)}
      {!!q.options?.length && q.isOther && <label className="wi-option">
        <input type="radio" name={String(index)} onChange={() => setOther(true)} />{t("wi.otherAnswer")}
      </label>}
    </div>}
    {other && <input className="wi-direction" name={`text-${index}`} type={q.isSecret ? "password" : "text"}
      autoComplete="off" required aria-label={q.question} />}
  </fieldset>;
}

export default function CodexInteraction({ ctx, attempt, refresh }: {
  ctx: RunCtx; attempt: WorkItemAttempt; refresh: () => void;
}) {
  const { sessionId, runId } = attempt;
  const { service } = ctx;
  const read = useCallback(() => service.listApprovals({ sessionId, runId, status: "PENDING" }), [service, sessionId, runId]);
  const { data, error } = useInboxQuery(read, 3000, 0);
  const [sent, setSent] = useState("");
  const [sending, setSending] = useState(false);
  const [failure, setFailure] = useState("");
  const card = data?.find(a => a.action.startsWith("codex."));
  if (!card) return error ? <p role="alert">{error}</p> : null;
  const { approvalId, params, action } = card;
  const questions = params.questions as Question[] | undefined;
  async function decide(decision: "approve" | "deny", response: ApprovalSummary["response"]) {
    setSending(true);
    setFailure("");
    try {
      await service.decideApproval({ sessionId, runId, approvalId, decision, response });
      setSent(approvalId);
      refresh();
    } catch (e) {
      setFailure(e instanceof Error ? e.message : String(e));
    } finally { setSending(false); }
  }
  return <form key={approvalId} className="wi-work-card wi-questions wi-interaction" onSubmit={e => {
    e.preventDefault();
    if (!questions || sending || sent === approvalId) return;
    const form = new FormData(e.currentTarget);
    const answers = Object.fromEntries(questions.map((q, i) =>
      [q.id, { answers: [form.get(`text-${i}`) ?? form.get(String(i))] }]));
    void decide("approve", { answers });
  }}>
    <h4>{t(questions ? "wi.codexQuestions" : action === "codex.command" ? "wi.commandRequest"
      : action === "codex.file_change" ? "wi.fileRequest" : "wi.permissionRequest")}</h4>
    {sent === approvalId ? <small role="status">{t("wi.replySent")}</small> : <fieldset disabled={sending}>
      {questions ? questions.map((q, i) => <QuestionField key={q.id} question={q} index={i} />)
        : ["reason", "command", "cwd", "grantRoot", "networkApprovalContext", "permissions"].map(field =>
          params[field] != null && <pre key={field}>{typeof params[field] === "string" ? params[field] : JSON.stringify(params[field], null, 2)}</pre>)}
      <div className="wi-actions">
        {questions ? <button type="submit" className="btn primary">{t("wi.replyContinue")}</button> : <>
          <button type="button" className="btn primary" onClick={() => void decide("approve", { mode: "once" })}>{t("wi.allowOnce")}</button>
          <button type="button" className="btn secondary" onClick={() => void decide("approve", { mode: "session" })}>{t("wi.allowSession")}</button>
          <button type="button" className="btn secondary" onClick={() => void decide("deny", { mode: "decline" })}>{t("wi.declineAction")}</button>
        </>}
        <button type="button" className="btn compact" onClick={() => void decide("deny", { mode: "cancel" })}>{t("wi.cancelTurn")}</button>
      </div>
    </fieldset>}
    {(failure || error) && <p role="alert">{failure || error}</p>}
  </form>;
}
