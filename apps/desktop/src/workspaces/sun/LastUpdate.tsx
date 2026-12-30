import { useEffect, useState } from "react";
import { t } from "../../app/i18n";
import type { RunView } from "../../types";

// Measure silence from durable activity. A successful poll is not progress.
export function LastUpdate({ run }: { run: RunView }) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, []);
  const last = run.events.at(-1);
  const n = Math.floor((now - Date.parse(last?.timestamp || last?.at || run.updatedAt)) / 1000);
  return n >= 15 ? <small className="omni-feedback" aria-live="off">{t("wi.lastSeen", { n })}</small> : null;
}
