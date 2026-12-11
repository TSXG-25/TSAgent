import { useEffect, useState } from "react";
import { AgentServiceClientError } from "../../types/service";

/** Poll one inbox resource. A refresh or scope change retires its previous read. */
export function useInboxQuery<T>(read: () => Promise<T>, intervalMs: number, revision: number) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const [loadedRevision, setLoadedRevision] = useState(-1);
  useEffect(() => {
    let current = true;
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      try {
        const next = await read();
        if (current) { setData(next); setLoadedRevision(revision); setError(""); }
      } catch (reason) {
        if (current) {
          if (reason instanceof AgentServiceClientError && reason.code === "WORK_ITEM_NOT_FOUND") setData(null);
          setError(reason instanceof Error ? reason.message : String(reason));
        }
      } finally {
        if (current) timer = setTimeout(refresh, intervalMs);
      }
    }
    void refresh();
    return () => { current = false; clearTimeout(timer); };
  }, [read, intervalMs, revision]);
  return { data, error, loadedRevision };
}
